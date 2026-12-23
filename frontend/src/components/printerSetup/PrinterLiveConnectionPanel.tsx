import { useMemo, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { AlertTriangle, KeyRound, Loader2 } from 'lucide-react';
import {
  devicesAPI,
  type GateState,
  type MaterialSlot,
  type PhysicalPrinter,
  type UserSpool,
} from '../../api/client';
import { feedAdapterFor, supportsEdgeSetup } from '../presetSlots/adapters';
import { EdgeConnectionSetup } from '../presetSlots/EdgeConnectionSetup';
import { LinkInstructions } from '../presetSlots/LinkInstructions';
import { toast } from '../Toast';
import type { OnboardingRouteId } from './onboardingTypes';

function gateSource(value: string | undefined): GateState['source'] {
  if (
    value === 'hh_snapshot' ||
    value === 'manual_orca' ||
    value === 'web_manual' ||
    value === 'provider_report'
  ) {
    return value;
  }
  return 'web_manual';
}

function slotToGate(slot: MaterialSlot): GateState | null {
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

export interface PrinterLiveConnectionPanelProps {
  printer: PhysicalPrinter;
  route?: OnboardingRouteId;
  connectionRef?: string;
  /** Address the person typed for a printer OrcaSlicer does not know; for the plugin only. */
  address?: string;
  onAddressLinked?: (address: string) => void;
  spools?: UserSpool[];
  autoConnect?: boolean;
  onConnectionObserved?: () => void;
  onKeyIssued?: (apiKey: string) => void;
  /**
   * Another workshop member's printer: only this OrcaSlicer's own link is
   * offered, as one more connection of the owner's card. FH Edge and the
   * printer's keys stay with the owner.
   */
  sharedHelper?: boolean;
  /**
   * The wizard connects a printer on one step and shows the rest on the next:
   * `setup` is the connecting itself, `extras` is everything else.
   */
  parts?: 'all' | 'setup' | 'extras';
}

/**
 * Renders the real production connection/pairing setup for any of the 10
 * FilamentHub adapters: Orca LAN Bridge (Bambu, Creality, Anycubic, FlashForge,
 * PrusaLink, Elegoo SDCP, Elegoo MQTT), OctoPrint Bridge, FH Edge, and
 * Moonraker / Happy Hare Spoolman-compat API key + LinkInstructions.
 */
export function PrinterLiveConnectionPanel({
  printer,
  route,
  connectionRef,
  address,
  onAddressLinked,
  spools = [],
  autoConnect = false,
  onConnectionObserved,
  onKeyIssued,
  sharedHelper = false,
  parts = 'all',
}: PrinterLiveConnectionPanelProps) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [issuedKey, setIssuedKey] = useState<string | null>(null);
  const [issuingKey, setIssuingKey] = useState(false);

  const system = printer.material_systems[0] ?? null;
  const adapter = system ? feedAdapterFor(system.provider) : null;

  const gates = useMemo(() => {
    if (!system) return [];
    return system.slots
      .filter((slot) => slot.active && slot.displayed !== false)
      .map(slotToGate)
      .filter((item): item is GateState => item !== null);
  }, [system]);

  if (!system || !adapter) return null;

  const hasActiveEdgeConnector = (printer.connectors ?? []).some(
    (conn) =>
      conn.transport === 'edge_agent' &&
      conn.material_system_id === system.id &&
      conn.active,
  );
  const showEdge = route === 'edge' || hasActiveEdgeConnector;
  const isManualOnly =
    route === 'manual' && system.provider === 'manual' && !hasActiveEdgeConnector;

  const context = {
    printer,
    system,
    gates,
    spools,
    linkConfirmed: printer.reports_feed,
    autoConnect,
    connectionRef,
    address,
    onAddressLinked,
    onConnectionObserved,
  };

  const handleIssueKey = async () => {
    setIssuingKey(true);
    try {
      const res = await devicesAPI.regenerateKey(printer.id);
      if (res.api_key) {
        setIssuedKey(res.api_key);
        onKeyIssued?.(res.api_key);
        await queryClient.invalidateQueries({ queryKey: ['physical-printers'] });
        await queryClient.invalidateQueries({
          queryKey: ['physical-printer-detail', printer.id],
        });
        toast.success(t('printerWizard.live.keyIssued'));
      } else {
        toast.error(t('printerWizard.live.keyMissing'));
      }
    } catch {
      toast.error(t('printerWizard.live.keyFailed'));
    } finally {
      setIssuingKey(false);
    }
  };

  if (isManualOnly) {
    return (
      <div className="rounded-2xl border border-white/10 bg-white/[0.03] px-4 py-3 text-xs text-purple-100/80">
        {t('printerWizard.live.manualMode')}
      </div>
    );
  }

  const baseUrl =
    typeof window !== 'undefined'
      ? `${window.location.origin}/api/v1/spool_compat`
      : 'https://filamenthub.ru/api/v1/spool_compat';

  if (sharedHelper) {
    const helperSetup = adapter.orcaBridge ? adapter.renderSetup?.(context) : null;
    if (!helperSetup) return null;
    return (
      <div className="space-y-2 rounded-2xl border border-white/10 bg-black/15 p-4">
        <p className="text-xs text-purple-100/80">{t('printerWorkspace.shared.connectionHelper')}</p>
        {helperSetup}
      </div>
    );
  }

  const showSetup = parts !== 'extras';
  const showExtras = parts !== 'setup';
  const renderedSetup = showSetup && !showEdge ? adapter.renderSetup?.(context) : null;
  const renderedSettings = showExtras ? adapter.renderSettings?.(context) : null;
  const renderedActions = showExtras ? adapter.renderActions?.(context) : null;

  return (
    // Takes no room when nothing below has anything to show.
    <div className="space-y-3 [&:not(:has(>:not(:empty)))]:hidden">
      {/* FH Edge route */}
      {showSetup && showEdge && (
        <div className="rounded-2xl border border-white/10 bg-black/15 p-4">
          {supportsEdgeSetup(system.provider, system.kind) ? (
            <EdgeConnectionSetup printer={printer} system={system} onConnectionObserved={onConnectionObserved} />
          ) : (
            <div className="flex items-start gap-2.5 text-xs text-amber-200">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" />
              <span>
                {t('printerWizard.live.edgeUnsupported')}
              </span>
            </div>
          )}
        </div>
      )}

      {/* Adapter-specific live setup (Bambu LAN, OctoPrint Bridge, Creality/Anycubic/FlashForge/PrusaLink/SDCP/Elegoo MQTT, Happy Hare Pairing) */}
      {renderedSetup && (
        <div className="rounded-2xl border border-white/10 bg-black/15 p-4 empty:hidden">
          {renderedSetup}
        </div>
      )}

      {/* Adapter-specific extra settings & actions (e.g. Happy Hare hostname / refresh, OctoPrint tool-slot routing) */}
      {(renderedSettings || renderedActions) && (
        <div className="flex flex-wrap items-center gap-3 rounded-2xl border border-white/10 bg-white/[0.03] px-4 py-3 empty:hidden">
          {renderedSettings}
          {renderedActions}
        </div>
      )}

      {/* Spoolman-compat API key + LinkInstructions (Happy Hare / Moonraker) */}
      {showExtras && adapter.link && !showEdge && (
        <div className="space-y-3 rounded-2xl border border-purple-400/25 bg-purple-500/[0.08] p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-start gap-2.5">
              <KeyRound className="mt-0.5 h-4 w-4 shrink-0 text-purple-300" />
              <div>
                <p className="text-sm font-semibold text-white">
                  {t('printerWizard.live.keyTitle')}
                </p>
                <p className="mt-0.5 text-xs text-purple-100/80">
                  {printer.has_api_key
                    ? t('printerWizard.live.keyExists')
                    : t('printerWizard.live.keyHint')}
                </p>
              </div>
            </div>
            <button
              type="button"
              disabled={issuingKey}
              onClick={() => void handleIssueKey()}
              className="inline-flex items-center gap-1.5 rounded-xl bg-purple-600 px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-purple-500 disabled:opacity-40"
            >
              {issuingKey ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <KeyRound className="h-3.5 w-3.5" />
              )}
              {issuedKey || printer.has_api_key
                ? t('printerWizard.live.reissue')
                : t('printerWizard.common.getKey')}
            </button>
          </div>
          {issuedKey && (
            <LinkInstructions
              link={adapter.link}
              baseUrl={baseUrl}
              apiKey={issuedKey}
            />
          )}
        </div>
      )}
    </div>
  );
}
