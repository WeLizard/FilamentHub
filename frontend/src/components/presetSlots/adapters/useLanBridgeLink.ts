import { useEffect, useEffectEvent, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import {
  isPluginEmbed,
  pluginTakesTypedAddress,
  requestPluginCapabilities,
  subscribeToPluginCapabilities,
} from '../../../utils/pluginBridge';
import type { LanBridgeResult, LanBridgeTarget } from '../../../utils/pluginBridge';
import { printerBridgeAPI } from '../../../api/client';
import { translateApiError } from '../../../utils/translateApiError';
import { getDeviceLinkState, latestDeviceContact, useNow } from '../../../utils/deviceLink';
import { toast } from '../../Toast';
import { pluginRecoveryFor } from './printerLink';
import type { PrinterCard, PrinterLinkContext } from './printerLink';
import { retryPairingStatusQuery } from '../pairingPolling';
import { useConnectionObserved } from '../useConnectionObserved';

// Outcomes that leave the one-time code unused, so a retry may send it again.
const KEEPS_PAIRING_CODE = new Set(['choose', 'permission', 'check_code']);

export interface LanBridgeRoute {
  /** Stored on the connector as its provider. */
  provider: string;
  /** The plugin capability without which this card can only inform. */
  capability: string;
  /** Section of `presetSlots` holding this printer family's wording. */
  textKey: string;
  configure: (
    physicalPrinterId: number, materialSystemId: number, pairingCode: string, target: LanBridgeTarget,
  ) => Promise<LanBridgeResult>;
  refresh: (physicalPrinterId: number, materialSystemId: number) => Promise<LanBridgeResult>;
  /**
   * A code only the person knows, asked on this card when the plugin cannot
   * find it and says so with one of `outcomes`. It goes to the plugin only.
   */
  secret?: {
    outcomes: ReadonlySet<string>;
    maxLength: number;
  };
}

/**
 * The OrcaSlicer route of a printer the plugin reads over the local network,
 * without its look: a small card in the printer's settings and a guide with
 * steps in the wizard both show it.
 *
 * The plugin takes what it needs from the printer's connection settings in
 * OrcaSlicer, from the printer itself and, for a printer no profile knows, from
 * the address typed in the wizard, so nothing is asked for but a code only the
 * person knows: it issues a pairing code and reports what the plugin answered.
 * A reading is asked for on connect and when the view opens. While OrcaSlicer
 * is open the plugin also follows the printer on its own to count a job's
 * filament.
 */
export function useLanBridgeLink({
  route,
  printer,
  system,
  prepareCard,
  autoConnect = false,
  connectionRef,
  address,
  onAddressLinked,
  onConnectionObserved,
  onLinked,
  refreshOnOpen = true,
  recovery,
  onRecoveryConsumed,
}: PrinterLinkContext & {
  route: LanBridgeRoute;
  /** Read a linked printer once when the view opens. */
  refreshOnOpen?: boolean;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const pluginEmbed = isPluginEmbed();
  const inWizard = Boolean(onConnectionObserved || prepareCard);
  // Null until the plugin has said what it can do.
  const [supported, setSupported] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const [outcome, setOutcome] = useState<string | null>(null);
  const [choices, setChoices] = useState<NonNullable<LanBridgeResult['candidates']>>([]);
  const [secret, setSecret] = useState('');
  const pairing = useRef<{ code: string; expiresAt: number } | null>(null);
  // The printer picked among several, so a code typed after it goes to the same one.
  const chosen = useRef<string | null>(null);
  const autoConnectAttempted = useRef(false);
  const refreshedOnOpen = useRef(false);
  const recoveryAttempted = useRef<string | null>(null);
  const now = useNow();
  const connector = (printer?.connectors ?? []).find(
    (item) => item.provider === route.provider
      && item.transport === 'orca_plugin_lan'
      && item.material_system_id === system?.id,
  ) ?? null;
  const canAct = pluginEmbed && supported === true;
  // Outside OrcaSlicer a printer linked only through FH Edge has nothing to show here.
  const relevant = inWizard || canAct || connector != null;

  const statusQuery = useQuery({
    queryKey: ['printer-bridge-status', printer?.id, system?.id],
    queryFn: () => printerBridgeAPI.status(printer!.id, system!.id),
    // Until it is saved as this make, the card has no such link to ask about.
    enabled: relevant && printer != null && system?.provider === route.provider,
    staleTime: 10_000,
    refetchOnWindowFocus: true,
    retry: retryPairingStatusQuery,
  });
  const paired = Boolean(statusQuery.data?.paired);
  const lastObservationAt = latestDeviceContact(
    statusQuery.data?.last_observation_at, connector?.status_observation?.received_at,
  );
  const freshData = getDeviceLinkState(lastObservationAt, now) === 'active';

  useEffect(() => {
    if (!pluginEmbed) return undefined;
    const unsubscribe = subscribeToPluginCapabilities((capabilities) => {
      setSupported(capabilities.has(route.capability));
    });
    requestPluginCapabilities();
    return unsubscribe;
  }, [pluginEmbed, route.capability]);

  useEffect(() => {
    // Another address is another printer: the earlier pick no longer applies.
    chosen.current = null;
  }, [address, connectionRef]);

  useConnectionObserved(lastObservationAt, onConnectionObserved);

  const run = async (request: () => Promise<{ card: PrinterCard; result: LanBridgeResult } | null>) => {
    setBusy(true);
    setOutcome(null);
    try {
      const answer = await request();
      if (!answer) return;
      const { card, result } = answer;
      setOutcome(result.ok && result.code === 'ok' ? null : result.code);
      setChoices(result.code === 'choose' ? result.candidates ?? [] : []);
      if (result.ok) setSecret('');
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['printer-bridge-status', card.printer.id, card.system.id] }),
        queryClient.invalidateQueries({ queryKey: ['physical-printers'] }),
      ]);
    } catch (err: unknown) {
      const response = (err as { response?: { data?: { detail?: unknown } } } | null)?.response;
      if (response) {
        toast.error(translateApiError(t, response.data?.detail, t('common.error')));
      } else {
        setOutcome('unavailable');
      }
    } finally {
      setBusy(false);
    }
  };

  const savedCard = (): PrinterCard | null => (printer && system ? { printer, system } : null);

  const connect = (chosenRef?: string, typed?: string) => run(async () => {
    const card = prepareCard ? await prepareCard() : savedCard();
    if (!card) return null;
    const selectedRecovery = pluginRecoveryFor(recovery, route.provider, card);
    let current = pairing.current;
    if (selectedRecovery && Date.parse(selectedRecovery.expiresAt) <= Date.now()) {
      onRecoveryConsumed?.(selectedRecovery.connector.id, selectedRecovery.code);
      throw new Error('recovery code expired');
    }
    if (selectedRecovery) {
      current = { code: selectedRecovery.code, expiresAt: Date.parse(selectedRecovery.expiresAt) };
    } else if (!current || current.expiresAt - Date.now() < 15_000) {
      const issued = await printerBridgeAPI.issuePairingCode(card.printer.id, card.system.id);
      current = { code: issued.pairing_code, expiresAt: Date.parse(issued.expires_at) };
    }
    if (chosenRef) chosen.current = chosenRef;
    const picked = chosenRef ?? (typed ? chosen.current : null);
    const target: LanBridgeTarget = picked ? { connectionRef: picked }
      : address && pluginTakesTypedAddress() ? { host: address }
        : connectionRef ? { connectionRef } : {};
    let result: LanBridgeResult;
    try {
      result = await route.configure(card.printer.id, card.system.id, current.code,
        typed ? { ...target, checkCode: typed } : target);
    } catch (err) {
      if (selectedRecovery) {
        pairing.current = null;
        onRecoveryConsumed?.(selectedRecovery.connector.id, selectedRecovery.code);
      }
      throw err;
    }
    if (result.ok && target.host) onAddressLinked?.(target.host);
    if (result.ok) onLinked?.();
    pairing.current = KEEPS_PAIRING_CODE.has(result.code) ? current : null;
    if (selectedRecovery && !KEEPS_PAIRING_CODE.has(result.code)) {
      onRecoveryConsumed?.(selectedRecovery.connector.id, selectedRecovery.code);
    }
    return { card, result };
  });

  const connectFromEffect = useEffectEvent(() => connect());
  const eligibleRecovery = printer && system ? pluginRecoveryFor(recovery, route.provider, { printer, system }) : null;
  useEffect(() => {
    if (!canAct || !eligibleRecovery) return;
    const key = `${eligibleRecovery.connector.id}:${eligibleRecovery.code}`;
    if (recoveryAttempted.current === key) return;
    recoveryAttempted.current = key;
    void connectFromEffect();
  }, [canAct, eligibleRecovery]);

  const refresh = () => run(async () => {
    const card = savedCard();
    return card && { card, result: await route.refresh(card.printer.id, card.system.id) };
  });

  const refreshFromEffect = useEffectEvent(() => refresh());

  useEffect(() => {
    if (!canAct || statusQuery.isLoading || busy) return;
    // A new address is a new connection even for a printer already linked.
    if (autoConnect && (!paired || address) && !autoConnectAttempted.current) {
      autoConnectAttempted.current = true;
      void connectFromEffect();
    } else if (refreshOnOpen && paired && !refreshedOnOpen.current) {
      // One read when the card opens; the page itself never polls the printer.
      refreshedOnOpen.current = true;
      void refreshFromEffect();
    }
  }, [address, autoConnect, busy, canAct, paired, refreshOnOpen, statusQuery.isLoading]);

  return {
    pluginEmbed,
    supported,
    canAct,
    relevant,
    now,
    connector,
    checking: statusQuery.isLoading,
    paired,
    lastObservationAt,
    freshData,
    busy,
    outcome,
    choices,
    secret,
    setSecret,
    connect,
    refresh,
  };
}
