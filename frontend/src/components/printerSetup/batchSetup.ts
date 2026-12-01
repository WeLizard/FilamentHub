import type { PhysicalPrinter, physicalPrintersAPI } from '../../api/client';
import type { PrinterSetupCandidate, PrinterSetupResult } from '../../utils/pluginBridge';
import type { PrinterSetupRoute } from '../../utils/printerSetupRecovery';
import { adapterForConnection, feedAdapterFor, setupTopologiesFor } from '../presetSlots/adapters';
import { initialTopology, topologyPayload } from '../presetSlots/adapters/topology';
import type { TopologySelection } from '../presetSlots/adapters/topology';

export type OrcaPermissionStatus =
  | 'idle'
  | 'pending'
  | 'denied'
  | 'cancelled'
  | 'expired'
  | 'granted';

export interface OrcaPermissionState {
  status: OrcaPermissionStatus;
  code: string | null;
  candidateRef?: string;
}

export const INITIAL_PERMISSION_STATE: OrcaPermissionState = {
  status: 'idle',
  code: null,
};

/** Map a local plugin setup result or error to an explicit permission state. */
export function permissionStateFromResult(
  result: PrinterSetupResult,
  candidateRef?: string,
): OrcaPermissionState {
  if (result.ok) {
    return { status: 'granted', code: null, candidateRef };
  }
  switch (result.code) {
    case 'host_permission':
      return { status: 'denied', code: 'host_permission', candidateRef };
    case 'cancelled':
      return { status: 'cancelled', code: 'cancelled', candidateRef };
    case 'expired':
      return { status: 'expired', code: 'expired', candidateRef };
    default:
      return { status: 'idle', code: result.code ?? 'failed', candidateRef };
  }
}

export function permissionStateFromError(
  error: unknown,
  candidateRef?: string,
): OrcaPermissionState {
  const message = error instanceof Error ? error.message.toLowerCase() : '';
  if (message.includes('timeout')) {
    return { status: 'expired', code: 'timeout', candidateRef };
  }
  return { status: 'idle', code: 'failed', candidateRef };
}

/** Log a secret-free diagnostic code for permission transitions. */
export function logPermissionTransition(state: OrcaPermissionState): void {
  if (state.status === 'idle' || state.status === 'pending') return;
  const code = state.code ?? state.status;
  // Intentionally logs only the stable reason code, never addresses or credentials.
  console.info(`[fh_printer_setup_permission] status=${state.status} code=${code}`);
}

export type BatchSaveStatus = 'idle' | 'saving' | 'saved' | 'error';

export interface BatchPrinterItem {
  candidate: PrinterSetupCandidate;
  /** Stable idempotency key preserved across retries so a printer is never duplicated. */
  requestId: string;
  name: string;
  modelId?: number | null;
  profileIds?: number[];
  provider: string;
  route: PrinterSetupRoute;
  topology: TopologySelection;
  probe: PrinterSetupResult | null;
  permission: OrcaPermissionState;
  probeError: string | null;
  saveStatus: BatchSaveStatus;
  saveError: string | null;
  savedPrinter: PhysicalPrinter | null;
  activated: boolean;
  observed: boolean;
  editing: boolean;
}

export function createManualBatchItem(params: {
  name: string;
  modelId: number | null;
  modelName?: string;
  profileIds: number[];
  provider: string;
  route: PrinterSetupRoute;
  topology: TopologySelection;
}): BatchPrinterItem {
  const id = crypto.randomUUID();
  return {
    candidate: {
      connectionRef: `manual-${id}`,
      label: params.name.trim() || params.modelName || 'Printer',
      physicalPrinterId: null,
      printerModel: params.modelName,
    },
    requestId: id,
    name: params.name.trim() || params.modelName || 'Printer',
    modelId: params.modelId,
    profileIds: params.profileIds,
    provider: params.provider,
    route: params.route,
    topology: params.topology,
    probe: null,
    permission: INITIAL_PERMISSION_STATE,
    probeError: null,
    saveStatus: 'idle',
    saveError: null,
    savedPrinter: null,
    activated: false,
    observed: false,
    editing: false,
  };
}

export function createBatchItem(
  candidate: PrinterSetupCandidate,
  defaultRouteFor: (providerId: string) => PrinterSetupRoute,
): BatchPrinterItem {
  const discovered = adapterForConnection(candidate.provider ?? 'moonraker');
  const providerId = discovered?.id ?? 'manual';
  const topologies = setupTopologiesFor(providerId, false);
  const route: PrinterSetupRoute = discovered?.onboarding?.orcaProbe
    ? 'orca'
    : defaultRouteFor(providerId);
  return {
    candidate,
    requestId: crypto.randomUUID(),
    name: candidate.label,
    provider: providerId,
    route,
    topology: initialTopology(topologies[0]),
    probe: null,
    permission: INITIAL_PERMISSION_STATE,
    probeError: null,
    saveStatus: 'idle',
    saveError: null,
    savedPrinter: null,
    activated: false,
    observed: false,
    editing: false,
  };
}

export function buildBatchCreatePayload(
  item: BatchPrinterItem,
  t: (key: string) => string,
): Parameters<typeof physicalPrintersAPI.create>[0] {
  const adapter = feedAdapterFor(item.provider);
  const topologies = setupTopologiesFor(item.provider, !item.probe);
  const manualTopology = topologyPayload(topologies, item.topology);
  const feedName = t(
    item.provider === 'manual'
      ? (topologies.find((choice) => choice.id === item.topology.choice)?.labelKey ?? adapter.labelKey)
      : adapter.labelKey,
  );
  const useProviderTopology = Boolean(item.probe || item.route !== 'manual') && adapter.topologyFromProvider;
  return {
    request_id: item.requestId,
    name: item.name.trim() || item.candidate.label || 'Printer',
    printer_id: item.modelId ?? null,
    printer_profile_ids: item.profileIds ?? [],
    ...(item.probe?.connection ? { connection: item.probe.connection } : {}),
    material_system: {
      name: feedName,
      provider: adapter.id,
      capabilities: adapter.capabilities,
      ...(useProviderTopology
        ? { kind: 'mmu' as const }
        : {
          ...manualTopology!,
          ...(manualTopology?.slots.length === 1 && manualTopology.slots[0].provider_index === 0
            ? { slot_count: 1 }
            : {}),
        }),
    },
  };
}
