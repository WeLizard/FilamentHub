/** One explicit physical device, optional local transport, and resumable setup. */
import { useCallback, useEffect, useId, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { ArrowLeft, ArrowRight, Box, Check, CheckCircle2, ChevronRight, Clock, Cpu, FileText, Globe, HelpCircle, Info, KeyRound, Loader2, Plus, RefreshCw, Save, ShieldCheck, Wifi, X } from 'lucide-react';
import type { AxiosError } from 'axios';
import { devicesAPI, edgeNodesAPI, physicalPrintersAPI, printersAPI } from '../api/client';
import type { MaterialSystem, PhysicalPrinter } from '../api/client';
import { useAuth } from '../contexts/AuthContext';
import { useDebounce } from '../hooks/useDebounce';
import { ModalOverlay } from './ModalOverlay';
import { ConfirmModal } from './ConfirmModal';
import { Dropdown } from './Dropdown';
import {
  adapterForConnection, adaptersForConnection, connectionAdapterFor, feedAdapterFor, isOctoKlipperConnection,
  setupAdaptersFor, setupTopologiesFor, supportsEdgeSetup,
} from './presetSlots/adapters';
import { EDGE_NODES_QUERY_KEY } from './edge/edgeNodesQueries';
import { LayeredPrinterIcon } from './icons/LayeredPrinterIcon';
import { TopologyEditor } from './presetSlots/TopologyEditor';
import { initialTopology, topologyFromSystem, topologyPayload } from './presetSlots/adapters/topology';
import type { TopologySelection } from './presetSlots/adapters/topology';
import type { FeedAdapter } from './presetSlots/adapters/types';
import type { Printer as CatalogPrinter } from '../types/api';
import { EdgeConnectionSetup } from './presetSlots/EdgeConnectionSetup';
import { LinkInstructions } from './presetSlots/LinkInstructions';
import { translateApiError } from '../utils/translateApiError';
import { clearPrinterSetupIntent, persistPrinterSetupIntent, readPrinterSetupIntent } from '../utils/printerSetupRecovery';
import type { PendingPrinterSetup, PrinterSetupRoute } from '../utils/printerSetupRecovery';
import {
  isPluginEmbed, requestPluginCapabilities, requestPrinterSetup, subscribeToPluginCapabilities,
  subscribeToLocalPrinterSetup,
} from '../utils/pluginBridge';
import type { PrinterSetupCandidate, PrinterSetupResult } from '../utils/pluginBridge';
import {
  buildBatchCreatePayload, createBatchItem, createManualBatchItem, INITIAL_PERMISSION_STATE, logPermissionTransition,
  permissionStateFromError, permissionStateFromResult,
} from './printerSetup/batchSetup';
import type { BatchPrinterItem, OrcaPermissionState } from './printerSetup/batchSetup';
import { setupWindowCopy } from './printerSetup/connectionLink';
import { PermissionStateCard } from './printerSetup/PermissionStateCard';
import { BatchPrinterReview } from './printerSetup/BatchPrinterReview';
import { WizardStepper } from './printerSetup/WizardStepper';
import { PrinterOnboardingPageWizard } from './printerSetup/PrinterOnboardingPageWizard';
import type { SlotSpoolRequest } from './presetSlots/PresetSlotsPanel';

export interface PrinterSetupWizardProps {
  onClose: () => void;
  onCompleted?: (savedIds: number[]) => void;
  onOpenPrinterSettings?: (printerId: number) => void;
  onOpenAddSpool?: (request?: SlotSpoolRequest) => void;
  initialProfileIds?: number[];
  initialName?: string;
  initialPrinterId?: number | null;
  physicalPrinter?: PhysicalPrinter;
  printerProfiles?: Array<{ id: number; name: string }>;
  variant?: 'modal' | 'page';
}

const control = 'w-full rounded-lg border border-white/20 bg-white/5 px-3 py-2 text-sm text-white';
const button = 'rounded-lg border border-white/20 px-3 py-2 text-sm text-white hover:bg-white/10 disabled:opacity-40';
const primaryButton = 'rounded-lg bg-purple-600 px-3 py-2 text-sm font-medium text-white hover:bg-purple-500 disabled:opacity-40';
const EMPTY_PRINTER_CANDIDATES: readonly PrinterSetupCandidate[] = [];

/** The route offered first. A provider paired by the plugin connects through
 *  OrcaSlicer only from inside it; elsewhere its other route is the usable one.
 *  FH Edge is that other route only for someone who already runs an Edge:
 *  offered to everyone, it sent people without one to a code nothing reads. */
function defaultRouteFor(adapter?: FeedAdapter, hasEdgeNode = false): PrinterSetupRoute {
  const methods = adapter?.onboarding?.methods ?? [];
  if (adapter?.orcaBridge && methods.length > 1 && !isPluginEmbed()) {
    return methods.find((method) => method !== 'orca' && (method !== 'edge' || hasEdgeNode))
      ?? methods[0] ?? 'manual';
  }
  return methods[0] ?? 'manual';
}

export function PrinterSetupWizard(props: PrinterSetupWizardProps) {
  if (props.variant === 'page') {
    return (
      <PrinterOnboardingPageWizard
        onClose={props.onClose}
        onCompleted={props.onCompleted}
        onOpenPrinterSettings={props.onOpenPrinterSettings}
        onOpenAddSpool={props.onOpenAddSpool}
        physicalPrinter={props.physicalPrinter}
      />
    );
  }
  return <ModalPrinterSetupWizard {...props} />;
}

function ModalPrinterSetupWizard({
  onClose, initialName = '', initialPrinterId = null, initialProfileIds = [], physicalPrinter,
  printerProfiles = [], variant = 'modal',
}: PrinterSetupWizardProps) {
  const isPageVariant = variant === 'page';
  const { t } = useTranslation();
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const [pending, setPending] = useState<PendingPrinterSetup | null>(() => (
    user ? readPrinterSetupIntent(user.id) : null
  ));
  const [step, setStep] = useState<'choose' | 'connection' | 'feed' | 'review' | 'batch-review'>(
    pending ? 'review' : physicalPrinter ? 'connection' : 'choose',
  );
  const [addingManual, setAddingManual] = useState(
    Boolean(!pending && !physicalPrinter && (initialName || initialPrinterId || initialProfileIds.length)),
  );
  const [name, setName] = useState(pending?.payload.name ?? physicalPrinter?.name ?? initialName);
  const [modelId, setModelId] = useState(pending?.payload.printer_id ?? initialPrinterId ?? 0);
  const [profileIds, setProfileIds] = useState(pending?.payload.printer_profile_ids ?? initialProfileIds);
  const [targetId, setTargetId] = useState(pending?.targetId ?? physicalPrinter?.id ?? 0);
  const [mode, setMode] = useState<PrinterSetupRoute>(pending?.route ?? (pending?.probe ? 'orca' : 'manual'));
  const [provider, setProvider] = useState(pending?.payload.material_system_update?.provider ?? pending?.payload.material_system?.provider ?? physicalPrinter?.material_systems[0]?.provider ?? 'manual');
  const [topology, setTopology] = useState(() => initialTopology(
    setupTopologiesFor(provider, false)[0],
  ));
  const [selectedModel, setSelectedModel] = useState<CatalogPrinter>();
  const [otherConnection, setOtherConnection] = useState(false);
  const [manualSettings, setManualSettings] = useState(false);
  const [customized, setCustomized] = useState(false);
  const [topologyDeclared, setTopologyDeclared] = useState(false);
  const [autoPrepared, setAutoPrepared] = useState<number | null>(null);
  const [autoProbes, setAutoProbes] = useState(() => new Set<string>());
  const [editTopology, setEditTopology] = useState(false);
  const [topologyBase, setTopologyBase] = useState<MaterialSystem | null>(null);
  const [connectionChosen, setConnectionChosen] = useState(Boolean(
    pending?.route && pending.route !== 'manual' || physicalPrinter?.material_systems[0]?.provider !== undefined
      && physicalPrinter.material_systems[0].provider !== 'manual',
  ));
  const [search, setSearch] = useState('');
  const [pluginReady, setPluginReady] = useState(false);
  const [discoveryReady, setDiscoveryReady] = useState(false);
  const setupSession = useId();
  const scanQuery = useQuery({
    queryKey: ['printer-setup-inventory', setupSession],
    queryFn: () => requestPrinterSetup('list'),
    networkMode: 'always',
    enabled: (step === 'choose' || step === 'connection' || mode === 'orca' || targetId > 0) && pluginReady && !pending,
    staleTime: Infinity,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    gcTime: 0,
  });
  const loadingConnections = scanQuery.isFetching;
  const scanResult = typeof scanQuery.data?.ok === 'boolean' ? scanQuery.data : undefined;
  const candidates = scanResult ? scanResult.candidates ?? EMPTY_PRINTER_CANDIDATES : null;
  const scanNotice = loadingConnections ? null
    : scanQuery.isError ? t('printerSetup.searchFailed')
      : scanResult && !scanResult.ok ? t(scanResult.code === 'cancelled' ? 'printerSetup.searchCancelled'
        : scanResult.code === 'auth' ? 'printerSetup.errors.auth' : 'printerSetup.searchFailed')
        : scanResult?.discoveryComplete === false ? t('printerSetup.searchIncomplete') : null;
  const scan = () => scanQuery.refetch({ cancelRefetch: false });
  const [hideSetupCandidates, setHideSetupCandidates] = useState(false);
  const [probe, setProbe] = useState<PrinterSetupResult | null>(pending?.probe ?? null);
  const [permissionState, setPermissionState] = useState<OrcaPermissionState>(INITIAL_PERMISSION_STATE);
  const [lastProbeCandidate, setLastProbeCandidate] = useState<PrinterSetupCandidate | undefined>(undefined);
  const [selectedCandidateRefs, setSelectedCandidateRefs] = useState<Set<string>>(() => new Set());
  const [batchItems, setBatchItems] = useState<BatchPrinterItem[]>([]);
  const [batchProbingRef, setBatchProbingRef] = useState<string | null>(null);
  const batchProbingLock = useRef(false);
  const [connectionRef, setConnectionRef] = useState(pending?.connectionRef);
  const [candidateModelHint, setCandidateModelHint] = useState<string | null>(null);
  const [appliedModelHint, setAppliedModelHint] = useState<string | null>(null);
  const [saved, setSaved] = useState<PhysicalPrinter | null>(null);
  const [activated, setActivated] = useState(false);
  const [observed, setObserved] = useState(false);
  const [localDialogOpen, setLocalDialogOpen] = useState(false);
  useEffect(() => {
    if (!isPluginEmbed()) return;
    return subscribeToLocalPrinterSetup((state) => setLocalDialogOpen(state.open));
  }, []);
  const [inventoryLinked, setInventoryLinked] = useState(false);
  const [finishInventory, setFinishInventory] = useState(false);
  const [manualBusy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const alive = useRef(true);
  const [error, setError] = useState<string | null>(null);
  const [issuedKey, setIssuedKey] = useState<string | null>(null);
  const [confirmKey, setConfirmKey] = useState(false);
  const debouncedSearch = useDebounce(search, 250);
  const { data: printers = [], isPending: loadingPrinters, isError: printersFailed, refetch: reloadPrinters } = useQuery({
    queryKey: ['physical-printers'], queryFn: ({ signal }) => physicalPrintersAPI.list(signal),
  });
  const { data: bindings = [] } = useQuery({
    queryKey: ['printer-bindings'],
    queryFn: ({ signal }) => physicalPrintersAPI.listBindings(signal),
    enabled: printers.length > 0,
  });
  // Whether this account already runs an FH Edge: only then is Edge a sensible default.
  const { data: edgeNodes } = useQuery({
    queryKey: EDGE_NODES_QUERY_KEY, queryFn: edgeNodesAPI.list, retry: false,
  });
  const hasEdgeNode = (edgeNodes?.length ?? 0) > 0;
  const routeFor = useCallback((item?: FeedAdapter) => defaultRouteFor(item, hasEdgeNode), [hasEdgeNode]);
  const { data: models } = useQuery({
    queryKey: ['printers', 'add-printer-picker', debouncedSearch],
    queryFn: () => printersAPI.list({ page: 1, size: 50, active_only: true,
      search: debouncedSearch.trim() || undefined }),
    enabled: step === 'choose' && addingManual && !targetId && !saved,
  });
  const { data: installed } = useQuery({
    queryKey: ['printer-candidates'], queryFn: physicalPrintersAPI.listInstalledCandidates,
    enabled: (step === 'choose' && addingManual || step === 'connection') && !targetId && !saved && initialProfileIds.length === 0,
  });
  const current = printers.find((item) => item.id === saved?.id) ?? saved;
  const selected = printers.find((item) => item.id === targetId)
    ?? (physicalPrinter?.id === targetId ? physicalPrinter : undefined);
  const existingSystem = selected?.material_systems[0];
  const modelLookupId = targetId ? selected?.printer_id ?? 0 : modelId;
  const { data: modelDetail } = useQuery({
    queryKey: ['printers', 'setup-model', modelLookupId], queryFn: () => printersAPI.get(modelLookupId),
    enabled: modelLookupId > 0 && selectedModel?.id !== modelLookupId && !pending && !saved,
  });
  if (modelDetail?.id === modelLookupId && selectedModel?.id !== modelLookupId) {
    setSelectedModel(modelDetail);
    // An explicit connection choice wins over catalog suggestions arriving late.
    if (!customized && !connectionChosen && !existingSystem) {
      const suggested = setupAdaptersFor(modelDetail).find((item) => item.onboarding?.matchesModel?.(modelDetail));
      if (suggested) {
        setProvider(suggested.id);
        setConnectionChosen(true);
        if (!manualSettings) setMode(routeFor(suggested));
        setTopology(initialTopology(setupTopologiesFor(suggested.id, false)[0]));
      }
    }
  }

  if (candidateModelHint && candidateModelHint !== appliedModelHint && !targetId && !modelId && installed?.length && !customized) {
    const normalizedHint = candidateModelHint.trim().toLowerCase();
    const matches = installed.filter((item) => (
      item.model.trim().toLowerCase() === normalizedHint
      || item.catalog_name?.trim().toLowerCase() === normalizedHint
    ));
    const [match] = matches;
    if (matches.length === 1) {
      setAppliedModelHint(candidateModelHint);
      setModelId(match.printer_id ?? 0);
      setProfileIds(match.printer_profile_id ? [match.printer_profile_id] : []);
    }
  }

  const adapter = feedAdapterFor(provider);
  const connectionAdapter = connectionAdapterFor(provider);
  const system = current?.material_systems[0];
  const savedAdapter = feedAdapterFor(system?.provider ?? provider);
  const topologies = setupTopologiesFor(provider, !probe && (!existingSystem || existingSystem.provider === 'manual'));
  const manualTopology = topologyPayload(topologies, topology);
  const setupAdapters = setupAdaptersFor(selectedModel, otherConnection);
  const methods = connectionChosen || probe ? adapter.onboarding?.methods ?? [] : [];
  const edgeAvailable = supportsEdgeSetup(existingSystem && !editTopology ? existingSystem.provider : provider,
    existingSystem && !editTopology ? existingSystem.kind : manualTopology?.kind);
  const valid = Boolean(targetId || name.trim()) && Boolean(probe || existingSystem && !editTopology || manualTopology)
    && (mode !== 'orca' || Boolean(probe?.ok) || adapter.onboarding?.orcaProbe !== true)
    && (mode !== 'edge' || edgeAvailable);
  const printerChoices = printers.map((item) => {
    const connections = bindings.filter((binding) => binding.physical_printer_id === item.id);
    const names = printerProfiles.filter((profile) => item.printer_profile_ids.includes(profile.id))
      .map((profile) => profile.name);
    const detail = [...new Set([
      ...names, ...connections.flatMap((binding) => [binding.preset_name, binding.display_endpoint]),
    ].filter(Boolean))].join(' / ');
    return { printer: item, detail };
  });
  const newCandidates = (candidates ?? []).filter((candidate) => !printers.some((item) => item.id === candidate.physicalPrinterId));
  const candidateAdapter = (candidate: PrinterSetupCandidate) => adapterForConnection(candidate.provider ?? 'moonraker');
  const exactCandidates = (candidates ?? []).filter((candidate) => targetId > 0 && candidate.physicalPrinterId === targetId);
  const [automaticProbe, setAutomaticProbe] = useState<{ key: string; candidate: PrinterSetupCandidate } | null>(null);
  const automaticCandidate = exactCandidates.length === 1 ? exactCandidates[0] : null;
  if (step === 'connection' && !customized && !pending && !saved && !probe && pluginReady && !manualBusy
    && !automaticProbe && automaticCandidate && candidateAdapter(automaticCandidate)?.onboarding?.orcaProbe === true
    && (!existingSystem || connectionAdapterFor(existingSystem.provider).id === 'manual')) {
    const key = `${targetId}:${automaticCandidate.connectionRef}`;
    if (!autoProbes.has(key)) {
      setAutoProbes(new Set([...autoProbes, key]));
      setAutomaticProbe({ key, candidate: automaticCandidate });
      setConnectionChosen(true);
      setMode('orca');
    }
  }

  const autoProbeQuery = useQuery({
    queryKey: ['printer-setup-link-probe', setupSession, automaticProbe?.key],
    queryFn: () => requestPrinterSetup('probe', { connectionRef: automaticProbe!.candidate.connectionRef, copy: setupWindowCopy(t) }),
    networkMode: 'always',
    enabled: automaticProbe !== null,
    staleTime: Infinity,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    gcTime: 0,
  });
  const busy = manualBusy || automaticProbe !== null;
  const [autoPermissionEvent, setAutoPermissionEvent] = useState<OrcaPermissionState | null>(null);
  const currentPermissionState = automaticProbe && autoProbeQuery.isFetching
    ? { status: 'pending' as const, code: null, candidateRef: automaticProbe.candidate.connectionRef }
    : permissionState;
  const completedAutoProbe = automaticProbe && !autoProbeQuery.isFetching && (autoProbeQuery.isSuccess || autoProbeQuery.isError)
    ? automaticProbe : null;
  if (completedAutoProbe) {
    const { candidate } = completedAutoProbe;
    const result = autoProbeQuery.data;
    const nextPermission = result
      ? permissionStateFromResult(result, candidate.connectionRef)
      : permissionStateFromError(autoProbeQuery.error, candidate.connectionRef);
    setAutomaticProbe(null);
    setLastProbeCandidate(candidate);
    setPermissionState(nextPermission);
    setAutoPermissionEvent(nextPermission);
    if (result?.ok && result.probeId && result.connection) {
      const resolvedProvider = result.provider ?? 'manual';
      setProbe(result);
      setProvider(resolvedProvider);
      setAutoPrepared(candidate.physicalPrinterId ?? targetId);
      setTopology(topologyFromSystem(setupTopologiesFor(resolvedProvider, false), existingSystem));
      if (candidate.physicalPrinterId) setTargetId(candidate.physicalPrinterId);
      if (!name.trim()) setName(result.printerHostname || candidate.label || 'Moonraker');
    } else if (result?.code !== 'cancelled' && nextPermission.status !== 'denied' && nextPermission.status !== 'expired') {
      setError(t(`printerSetup.errors.${result?.code ?? 'failed'}`, { defaultValue: t('printerSetup.failed') }));
    }
  }

  const isCompatibleCandidate = (candidate: PrinterSetupCandidate) => {
    if (candidate.physicalPrinterId != null) return candidate.physicalPrinterId === targetId;
    const discoveredAdapter = candidateAdapter(candidate);
    if (!discoveredAdapter) return false;
    const knownConnections = new Set(bindings
      .filter((binding) => binding.physical_printer_id === targetId && binding.status !== 'conflict')
      .flatMap((binding) => adaptersForConnection(binding.provider).map((item) => item.id)));
    if (existingSystem && existingSystem.provider !== 'manual') {
      knownConnections.add(connectionAdapterFor(existingSystem.provider).id);
    }
    if (knownConnections.size > 0) return knownConnections.has(discoveredAdapter.id);
    const knownModel = selectedModel ?? modelDetail;
    const modelMatches = knownModel
      ? setupAdaptersFor(knownModel, true).filter((item) => item.onboarding?.matchesModel?.(knownModel))
      : [];
    return modelMatches.length === 0 || modelMatches.some((item) => item.id === discoveredAdapter.id);
  };
  const compatibleUnboundCandidates = (candidates ?? []).filter(
    (candidate) => candidate.physicalPrinterId == null && isCompatibleCandidate(candidate),
  );
  // The Orca profile says "Octo/Klipper": the printer may run either one.
  const octoKlipper = targetId > 0 && bindings.some((binding) => binding.physical_printer_id === targetId
    && binding.status !== 'conflict' && isOctoKlipperConnection(binding.provider));
  // A server-owned physical binding outranks model compatibility. Unbound
  // discoveries are always presented for an explicit choice; next to an
  // "Octo/Klipper" binding too, since that one does not say which it is.
  const setupCandidates = targetId > 0
    ? (exactCandidates.length > 0
      ? (octoKlipper ? [...exactCandidates, ...compatibleUnboundCandidates] : exactCandidates)
      : compatibleUnboundCandidates)
    : newCandidates;
  const visibleSetupCandidates = hideSetupCandidates ? [] : setupCandidates;
  if (targetId && selected && !pending && !saved && !customized && autoPrepared !== targetId) {
    const existingAdapter = existingSystem && existingSystem.provider !== 'manual' ? feedAdapterFor(existingSystem.provider) : undefined;
    const named = existingAdapter?.id === existingSystem?.provider ? existingAdapter : undefined;
    const choices = new Set(bindings.filter((binding) => binding.physical_printer_id === targetId && binding.status !== 'conflict')
      .map((binding) => adapterForConnection(binding.provider)?.id).filter(Boolean));
    const ambiguous = bindings.some((binding) => binding.physical_printer_id === targetId
      && binding.status !== 'conflict' && isOctoKlipperConnection(binding.provider));
    // "Octo/Klipper" names no protocol: picking the OctoPrint bridge for it sent
    // Klipper printers to a plugin they cannot run. Let the person choose.
    const found = named ?? (choices.size === 1 && !ambiguous ? feedAdapterFor([...choices][0]!) : undefined);
    if (found) {
      setAutoPrepared(targetId);
      setProvider(found.id); setConnectionChosen(true);
      setTopology(topologyFromSystem(setupTopologiesFor(found.id, false), existingSystem));
      setMode(found.onboarding?.orcaProbe ? (isPluginEmbed() ? 'orca' : found.onboarding.methods.includes('native') ? 'native' : 'manual')
        : routeFor(found));
    }
  }

  useEffect(() => {
    if (autoPermissionEvent) logPermissionTransition(autoPermissionEvent);
  }, [autoPermissionEvent]);

  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; };
  }, []);
  useEffect(() => {
    if (!isPluginEmbed()) return;
    const unsubscribe = subscribeToPluginCapabilities((caps) => {
      setPluginReady(caps.has('printer-setup-v1'));
      setDiscoveryReady(caps.has('printer-discovery-v1'));
    });
    requestPluginCapabilities();
    return unsubscribe;
  }, []);

  const invalidate = async () => {
    await Promise.all(['physical-printers', 'devices', 'printer-bindings', 'printer-connections-pending']
      .map((key) => queryClient.invalidateQueries({ queryKey: [key] })));
  };
  const run = async (action: () => Promise<void>) => {
    if (busyRef.current || automaticProbe) return;
    busyRef.current = true;
    setBusy(true); setError(null);
    try { await action(); }
    catch (err) {
      const detail = (err as AxiosError<{ detail: unknown }>).response?.data?.detail;
      if (alive.current) setError(translateApiError(t, detail, t('printerSetup.failed')));
    } finally {
      busyRef.current = false;
      if (alive.current) setBusy(false);
    }
  };
  const [selectionInventory, setSelectionInventory] = useState(candidates);
  if (selectionInventory !== candidates) {
    setSelectionInventory(candidates);
    if (isPageVariant && candidates && candidates.length >= 2 && selectedCandidateRefs.size === 0) {
      const recognized = candidates.filter((item) => item.physicalPrinterId == null && Boolean(item.printerModel));
      if (recognized.length > 0) setSelectedCandidateRefs(new Set(recognized.map((item) => item.connectionRef)));
    }
  }

  const inspect = (candidate?: PrinterSetupCandidate) => run(async () => {
    setProbe(null);
    setLastProbeCandidate(candidate);
    if (candidate?.physicalPrinterId && targetId && candidate.physicalPrinterId !== targetId) {
      setError(t('printerSetup.otherCard')); return;
    }
    setPermissionState({ status: 'pending', code: null, candidateRef: candidate?.connectionRef });
    const copy = setupWindowCopy(t);
    let result: PrinterSetupResult;
    try {
      result = await requestPrinterSetup(candidate ? 'probe' : 'manual', {
        ...(candidate ? { connectionRef: candidate.connectionRef } : {}), copy,
      });
    } catch (err) {
      if (!alive.current) return;
      const errState = permissionStateFromError(err, candidate?.connectionRef);
      if (errState.status === 'expired') {
        setPermissionState(errState);
        logPermissionTransition(errState);
        return;
      }
      setPermissionState(INITIAL_PERMISSION_STATE);
      throw err;
    }
    if (!alive.current) return;
    const nextPerm = permissionStateFromResult(result, candidate?.connectionRef);
    setPermissionState(nextPerm);
    logPermissionTransition(nextPerm);
    if (result.code === 'cancelled') return;
    if (!result.ok) {
      if (nextPerm.status !== 'denied' && nextPerm.status !== 'expired') {
        setError(t('printerSetup.errors.' + result.code, { defaultValue: t('printerSetup.failed') }));
      }
      return;
    }
    if (!result.probeId || !result.connection) throw new Error('probe failed');
    setProbe(result); setProvider(result.provider ?? 'manual');
    setAutoPrepared(candidate?.physicalPrinterId ?? targetId);
    setTopology(topologyFromSystem(setupTopologiesFor(result.provider ?? 'manual', false), existingSystem));
    if (candidate?.physicalPrinterId) setTargetId(candidate.physicalPrinterId);
    if (!name.trim()) setName(result.printerHostname || candidate?.label || 'Moonraker');
  });

  const toggleCandidateSelection = (ref: string) => {
    setSelectedCandidateRefs((prev) => {
      const next = new Set(prev);
      if (next.has(ref)) next.delete(ref);
      else next.add(ref);
      return next;
    });
  };
  const allNewSelected = newCandidates.length > 0
    && newCandidates.every((candidate) => selectedCandidateRefs.has(candidate.connectionRef));
  const toggleSelectAllCandidates = () => {
    if (allNewSelected) {
      setSelectedCandidateRefs(new Set());
    } else {
      setSelectedCandidateRefs(new Set(newCandidates.map((candidate) => candidate.connectionRef)));
    }
  };
  const openBatchReview = (refs?: string[]) => {
    const targetRefs = refs ?? Array.from(selectedCandidateRefs);
    const selectedCandidates = newCandidates.filter((candidate) => targetRefs.includes(candidate.connectionRef));
    if (selectedCandidates.length === 0) return;
    setBatchItems((prev) => {
      const byRef = new Map(prev.map((item) => [item.candidate.connectionRef, item]));
      return selectedCandidates.map((candidate) => (
        byRef.get(candidate.connectionRef)
        ?? createBatchItem(candidate, (providerId) => routeFor(feedAdapterFor(providerId)))
      ));
    });
    setError(null);
    setStep('batch-review');
  };
  const updateBatchItem = (ref: string, updater: (item: BatchPrinterItem) => BatchPrinterItem) => {
    setBatchItems((prev) => prev.map((item) => (
      item.candidate.connectionRef === ref ? updater(item) : item
    )));
  };
  const probeBatchItem = async (ref: string) => {
    if (batchProbingLock.current || busyRef.current) return;
    const item = batchItems.find((entry) => entry.candidate.connectionRef === ref);
    if (!item) return;
    batchProbingLock.current = true;
    setBatchProbingRef(ref);
    updateBatchItem(ref, (entry) => ({
      ...entry,
      probeError: null,
      permission: { status: 'pending', code: null, candidateRef: ref },
    }));
    try {
      const result = await requestPrinterSetup('probe', { connectionRef: ref, copy: setupWindowCopy(t) });
      if (!alive.current) return;
      const nextPerm = permissionStateFromResult(result, ref);
      logPermissionTransition(nextPerm);
      if (!result.ok) {
        updateBatchItem(ref, (entry) => ({
          ...entry,
          permission: nextPerm,
          probeError: nextPerm.status === 'idle'
            ? t('printerSetup.errors.' + result.code, { defaultValue: t('printerSetup.failed') })
            : null,
        }));
        return;
      }
      const nextProvider = result.provider ?? 'manual';
      updateBatchItem(ref, (entry) => ({
        ...entry,
        probe: result,
        provider: nextProvider,
        topology: initialTopology(setupTopologiesFor(nextProvider, false)[0]),
        permission: nextPerm,
        probeError: null,
      }));
    } catch (err) {
      if (!alive.current) return;
      const errState = permissionStateFromError(err, ref);
      logPermissionTransition(errState);
      updateBatchItem(ref, (entry) => ({
        ...entry,
        permission: errState,
        probeError: errState.status === 'idle' ? t('printerSetup.failed') : null,
      }));
    } finally {
      batchProbingLock.current = false;
      if (alive.current) setBatchProbingRef(null);
    }
  };
  const saveSingleBatchItem = async (item: BatchPrinterItem) => {
    if (item.saveStatus === 'saved') return;
    const ref = item.candidate.connectionRef;
    updateBatchItem(ref, (entry) => ({ ...entry, saveStatus: 'saving', saveError: null }));
    try {
      const printer = await physicalPrintersAPI.create(buildBatchCreatePayload(item, t));
      let itemActivated = false;
      let itemObserved = false;
      if (item.probe?.ok && item.probe.probeId) {
        try {
          const actResult = await requestPrinterSetup('activate', {
            probeId: item.probe.probeId,
            physicalPrinterId: printer.id,
          });
          if (actResult.ok) {
            itemActivated = true;
            itemObserved = actResult.observed === true;
          }
        } catch {
          // Printer card is already saved; local activation can be retried from the card.
        }
      }
      if (!alive.current) return;
      updateBatchItem(ref, (entry) => ({
        ...entry,
        saveStatus: 'saved',
        saveError: null,
        savedPrinter: printer,
        activated: itemActivated,
        observed: itemObserved,
        editing: false,
      }));
    } catch (err) {
      if (!alive.current) return;
      const detail = (err as AxiosError<{ detail: unknown }>).response?.data?.detail;
      const message = translateApiError(t, detail, t('printerSetup.failed'));
      updateBatchItem(ref, (entry) => ({
        ...entry,
        saveStatus: 'error',
        saveError: message,
      }));
    }
  };
  const saveBatchAll = () => run(async () => {
    const pendingItems = batchItems.filter((item) => item.saveStatus !== 'saved');
    for (const item of pendingItems) {
      if (!alive.current) break;
      await saveSingleBatchItem(item);
    }
    if (alive.current) await invalidate();
  });
  const retryBatchSaveItem = (ref: string) => run(async () => {
    const item = batchItems.find((entry) => entry.candidate.connectionRef === ref);
    if (!item || item.saveStatus === 'saved') return;
    await saveSingleBatchItem(item);
    if (alive.current) await invalidate();
  });
  const activate = async (printer: PhysicalPrinter, checked: PrinterSetupResult | null) => {
    if (!checked) return;
    const result = await requestPrinterSetup('activate', {
      probeId: checked.probeId, physicalPrinterId: printer.id,
    });
    if (!result.ok) { setError(t('printerSetup.savedConnectionFailed')); return; }
    setActivated(true);
    setObserved(result.observed === true);
    setInventoryLinked(result.inventoryLinked === true);
    await invalidate();
  };
  const save = () => run(async () => {
    if (saved) { await activate(saved, probe); return; }
    if (!user) return;
    if (!pending && mode === 'edge' && !edgeAvailable) {
      setError(t('printerSetup.edgeUnsupported')); return;
    }
    const changingTopology = existingSystem && editTopology;
    const baseSystem = topologyBase ?? existingSystem;
    const feedName = t(provider === 'manual'
      ? (topologies.find((item) => item.id === topology.choice)?.labelKey ?? adapter.labelKey)
      : adapter.labelKey);
    const oldAdapter = feedAdapterFor(baseSystem?.provider ?? provider);
    const generatedNames = [oldAdapter.labelKey, ...(oldAdapter.onboarding?.topologies.map((item) => item.labelKey) ?? [])].map((key) => t(key));
    const intent: PendingPrinterSetup = pending ?? {
      targetId, probe, route: mode,
      ...(connectionRef ? { connectionRef } : {}),
      payload: {
        request_id: crypto.randomUUID(), name: name.trim() || selected?.name || 'Printer',
        printer_id: modelId || null, printer_profile_ids: profileIds,
        ...(probe?.connection ? { connection: probe.connection } : {}),
        ...(changingTopology ? {
          material_system_id: existingSystem.id,
          material_system_update: { ...manualTopology!, provider,
            ...(baseSystem && generatedNames.includes(baseSystem.name) ? { name: feedName } : {}),
            expected_slots: baseSystem!.slots.map((slot) => ({ material_slot_id: slot.id,
              expected_revision: slot.assignment_revision,
              expected_spool_id: slot.assignment?.spool_id ?? slot.legacy_projection?.spool_id ?? null })) },
        } : {}),
        ...(selected?.material_systems.length ? {} : { material_system: {
          name: feedName, provider: adapter.id,
          capabilities: adapter.capabilities,
          ...((probe || !topologyDeclared && mode !== 'manual') && adapter.topologyFromProvider ? { kind: 'mmu' }
            : { ...manualTopology!, ...(manualTopology?.slots.length === 1 && manualTopology.slots[0].provider_index === 0
              ? { slot_count: 1 } : {}) }),
        } }),
      },
    };
    // Persist the exact request before sending: reopening after response loss
    // must resume it, not manufacture a fresh physical printer.
    if (!persistPrinterSetupIntent(user.id, intent)) {
      setError(t('printerSetup.recoveryUnavailable')); return;
    }
    setPending(intent);
    let printer: PhysicalPrinter;
    try {
      printer = intent.targetId
        ? await physicalPrintersAPI.setupConnection(intent.targetId, intent.payload)
        : await physicalPrintersAPI.create(intent.payload);
    } catch (err) {
      const status = (err as AxiosError).response?.status;
      if (status && status >= 400 && status < 500) {
        setPending(null); clearPrinterSetupIntent(user.id, intent.payload.request_id);
      }
      throw err;
    }
    setSaved(printer); setProbe(intent.probe); setPending(null);
    clearPrinterSetupIntent(user.id, intent.payload.request_id);
    await invalidate();
    await activate(printer, intent.probe);
  });
  const issueKey = () => run(async () => {
    if (!current) return;
    const result = await devicesAPI.regenerateKey(current.id);
    setIssuedKey(result.api_key);
    setInventoryLinked(false); setConfirmKey(false);
    await invalidate();
  });
  const close = () => { if (!busyRef.current) onClose(); };
  const choose = (printer?: PhysicalPrinter, goToConnection = false) => {
    setManualSettings(false); setAutoPrepared(null); setCustomized(false); setTopologyDeclared(false);
    setTargetId(printer?.id ?? 0); setName(printer?.name ?? '');
    setModelId(0); setProfileIds([]); setSearch('');
    changeProvider(printer?.material_systems[0]?.provider ?? 'manual');
    setTopology(topologyFromSystem(setupTopologiesFor(printer?.material_systems[0]?.provider ?? 'manual', false), printer?.material_systems[0]));
    setSelectedModel(undefined); setOtherConnection(false); setEditTopology(false); setTopologyBase(null);
    setConnectionChosen(Boolean(printer?.material_systems[0]?.provider && printer.material_systems[0].provider !== 'manual'));
    setProbe(null); setPermissionState(INITIAL_PERMISSION_STATE); setLastProbeCandidate(undefined); setConnectionRef(undefined); setCandidateModelHint(null);
    setHideSetupCandidates(false);
    setMode('manual'); setError(null);
    if (printer || goToConnection) {
      setAddingManual(false);
      setStep('connection');
    } else {
      setAddingManual(true);
      setStep('choose');
    }
  };
  const changeProvider = (value: string, preserveConnectionRef = false) => {
    setProvider(value); setProbe(null); setPermissionState(INITIAL_PERMISSION_STATE);
    if (!preserveConnectionRef) setConnectionRef(undefined);
    setError(null);
    setTopology(topologyFromSystem(setupTopologiesFor(value, false), existingSystem));
  };
  const changeTopology = (value: TopologySelection) => {
    setCustomized(true); setTopologyDeclared(true);
    const choice = topologies.find((item) => item.id === value.choice)!;
    const nextProvider = choice.provider!;
    setTopology(value); setProvider(nextProvider); setError(null);
    if (nextProvider !== provider) {
      setConnectionChosen(true);
    }
    if (mode !== 'manual' && (!feedAdapterFor(nextProvider).onboarding?.methods.includes(mode)
      || mode === 'edge' && !supportsEdgeSetup(nextProvider, choice.kind))) setMode('manual');
  };
  const chooseModel = (model?: CatalogPrinter) => {
    setSelectedModel(model); setModelId(model?.id ?? 0); setProfileIds(initialProfileIds);
    setOtherConnection(false); setMode('manual');
    const suggested = setupAdaptersFor(model).find((item) => item.onboarding?.matchesModel?.(model!));
    const nextProvider = suggested?.id ?? 'manual';
    changeProvider(nextProvider, Boolean(connectionRef)
      && connectionAdapterFor(nextProvider).id === connectionAdapter.id);
    if (suggested && !manualSettings) setMode(routeFor(suggested));
    setConnectionChosen(Boolean(suggested));
    if (model && (!name.trim() || name === selectedModel?.name)) setName(model.name);
  };
  const chooseCandidate = (candidate: PrinterSetupCandidate, fromPicker = false) => {
    const linkedPrinter = printers.find((item) => item.id === candidate.physicalPrinterId);
    if (fromPicker) choose(linkedPrinter, true);
    const discoveredAdapter = candidateAdapter(candidate);
    if (!discoveredAdapter?.onboarding) return;
    const nextTargetId = candidate.physicalPrinterId ?? (fromPicker ? 0 : targetId);
    setTargetId(nextTargetId);
    setName(fromPicker ? (linkedPrinter?.name ?? candidate.label) : (name.trim() || candidate.label));
    setCandidateModelHint(candidate.printerModel ?? null);
    setProvider(discoveredAdapter.id);
    const candidateSystem = linkedPrinter?.material_systems[0] ?? existingSystem;
    setTopology(topologyFromSystem(setupTopologiesFor(discoveredAdapter.id, false), candidateSystem));
    setConnectionChosen(true);
    setError(null);
    if (fromPicker) setHideSetupCandidates(true);
    if (candidateSystem && connectionAdapterFor(candidateSystem.provider).id !== discoveredAdapter.id) {
      setEditTopology(true); setTopologyBase(candidateSystem);
    }
    if (discoveredAdapter.onboarding.orcaProbe) {
      setConnectionRef(undefined);
      setMode('orca');
      void inspect(candidate);
      return;
    }
    setProbe(null);
    setConnectionRef(candidate.connectionRef);
    setMode(routeFor(discoveredAdapter));
  };
  const checkInventory = () => run(async () => {
    if (!current || !probe?.connection) return;
    const checked = await requestPrinterSetup('probe', { connectionRef: probe.connection.connection_ref });
    if (!checked.ok || !checked.probeId || !checked.connection) { setError(t('printerSetup.errors.' + checked.code, { defaultValue: t('printerSetup.failed') })); return; }
    setProbe(checked);
    await activate(current, checked);
  });
  const back = () => {
    if (busyRef.current || pending) return;
    setError(null);
    if (step === 'review') { setStep('feed'); return; }
    if (step === 'feed') { setStep('connection'); return; }
    if (step === 'batch-review') { setStep('choose'); return; }
    if (step === 'connection') {
      if (physicalPrinter) return;
      setTargetId(0); setProbe(null); setPermissionState(INITIAL_PERMISSION_STATE);
      setLastProbeCandidate(undefined); setConnectionRef(undefined); setCandidateModelHint(null);
      setHideSetupCandidates(false);
      setStep('choose');
      return;
    }
    if (step === 'choose' && addingManual) {
      setAddingManual(false);
    }
  };
  const continueManually = () => {
    if (step === 'choose') {
      choose();
      setHideSetupCandidates(true);
      return;
    }
    setMode('manual'); setProbe(null); setPermissionState(INITIAL_PERMISSION_STATE); setConnectionRef(undefined); setError(null);
  };
  const candidateDetails = (candidate: PrinterSetupCandidate) => {
    const source = candidate.source ?? (discoveryReady ? 'profile' : 'orca');
    const sourceLabel = t(`printerSetup.sources.${source}`);
    const discoveredAdapter = candidateAdapter(candidate);
    const providerLabel = discoveredAdapter?.onboarding
      ? t(discoveredAdapter.onboarding.connectionLabelKey)
      : null;
    return [...new Set([sourceLabel, providerLabel, candidate.printerModel].filter(Boolean))].join(' · ');
  };
  const searchActions = <div className="flex flex-wrap gap-2">
    <button type="button" disabled={loadingConnections} className={button} onClick={() => void scan()}>
      <RefreshCw className="mr-1 inline h-4 w-4" />{t('printerSetup.retrySearch')}
    </button>
    <button type="button" className={button} onClick={continueManually}>{t('printerSetup.manualFallback')}</button>
  </div>;
  const queueCurrentAndAddAnother = () => {
    if (!name.trim()) return;
    const item = createManualBatchItem({
      name,
      modelId: modelId || null,
      modelName: selectedModel?.name,
      profileIds,
      provider,
      route: mode,
      topology,
    });
    setBatchItems((prev) => [...prev, item]);
    // Reset form cleanly for the next printer while staying on setup
    setName('');
    setModelId(0);
    setSelectedModel(undefined);
    setProfileIds([]);
    setSearch('');
    setProvider('manual');
    setTopology(initialTopology(setupTopologiesFor('manual', false)[0]));
    setConnectionChosen(false);
    setOtherConnection(false);
    setMode('manual');
    setProbe(null);
    setPermissionState(INITIAL_PERMISSION_STATE);
    setError(null);
    setCustomized(false);
  };
  const openQueuedBatchReview = () => {
    if (name.trim()) {
      const item = createManualBatchItem({
        name,
        modelId: modelId || null,
        modelName: selectedModel?.name,
        profileIds,
        provider,
        route: mode,
        topology,
      });
      setBatchItems((prev) => [...prev, item]);
    }
    setStep('batch-review');
  };
  const submitLabel = pending
    ? 'printerSetup.resumeButton'
    : adapter.orcaBridge && mode === 'orca'
      ? 'printerSetup.saveAndConnect'
      : targetId ? 'printerSetup.connect' : 'printerSetup.save';
  const batchUnsavedCount = batchItems.filter((item) => item.saveStatus !== 'saved').length;
  const batchAllSaved = batchItems.length > 0 && batchUnsavedCount === 0;
  const dialogWidthClass = step === 'batch-review'
    ? 'max-w-6xl'
    : step === 'choose' && newCandidates.length >= 2
      ? 'max-w-4xl'
      : 'max-w-2xl';
  const previewFeedLabel = probe?.provider === 'happy_hare'
    ? t('printerSetup.detectedHappyHare', { count: probe.gateCount ?? 0 })
    : adapter.topologyFromProvider && mode !== 'manual' && !probe
      ? t('printerSetup.batch.feedAutoAfterConnect')
      : t(topologies.find((choice) => choice.id === topology.choice)?.labelKey ?? adapter.labelKey);
  const canAdvanceFromChoose = Boolean(targetId || name.trim());
  const canAdvanceFromConnection = (mode !== 'orca' || Boolean(probe?.ok) || adapter.onboarding?.orcaProbe !== true)
    && (mode !== 'edge' || edgeAvailable);
  const canAdvanceFromFeed = Boolean(probe || (existingSystem && !editTopology) || manualTopology);
  const displayPrinterName = name.trim() || selected?.name || selectedModel?.name || t('printerSetup.preview.untitled');

  const handleStepNext = () => {
    setError(null);
    if (step === 'choose' && addingManual && canAdvanceFromChoose) {
      setStep('connection');
    } else if (step === 'connection' && canAdvanceFromConnection) {
      setStep('feed');
    } else if (step === 'feed' && canAdvanceFromFeed) {
      setStep('review');
    }
  };

  const wizardCard = (
    <div
      role={isPageVariant ? 'region' : 'dialog'}
      aria-modal={isPageVariant ? undefined : 'true'}
      aria-labelledby="printer-setup-title"
      className={isPageVariant
        ? 'flex w-full flex-col overflow-hidden rounded-2xl border border-white/15 bg-white/[0.04] backdrop-blur-md text-white shadow-2xl'
        : `flex max-h-[calc(100dvh-2rem)] w-full ${dialogWidthClass} flex-col overflow-hidden rounded-2xl border border-purple-200/20 bg-gradient-to-br from-[#200f36] via-[#2a1345] to-[#1a0d2e] text-white shadow-2xl`}
    >
      {!isPageVariant && (
        <div className="flex items-center justify-between border-b border-purple-200/15 px-6 py-4">
          <h2 id="printer-setup-title" className="text-lg font-semibold">{t(physicalPrinter ? 'printerSetup.connectionSettings' : 'printerSetup.title')}</h2>
          <button type="button" disabled={busy} onClick={close} aria-label={t('common.close')} className="rounded-lg p-1 text-purple-200/70 hover:bg-white/10 hover:text-white"><X className="h-5 w-5" /></button>
        </div>
      )}
      <WizardStepper
        currentStep={current ? 'done' : step}
        onSelectStep={(targetStep) => {
          if (busy || pending) return;
          if (physicalPrinter && targetStep === 'choose') return;
          setStep(targetStep);
        }}
      />
      <form className="flex min-h-0 flex-col" onSubmit={(event) => {
        event.preventDefault();
        if (step === 'choose' && addingManual && canAdvanceFromChoose) { handleStepNext(); return; }
        if (step === 'connection' && canAdvanceFromConnection) { handleStepNext(); return; }
        if (step === 'feed' && canAdvanceFromFeed) { handleStepNext(); return; }
        if (step === 'review' && (valid || pending || saved)) { void save(); return; }
        if (step === 'batch-review' && batchUnsavedCount > 0 && !batchProbingRef) void saveBatchAll();
      }}>
        <div className={isPageVariant ? 'space-y-5 px-6 py-6 sm:px-8 sm:py-7' : 'space-y-4 overflow-y-auto px-6 py-5'}>
          {current ? <>
            <h3 className="flex items-center gap-2 font-medium"><Check className="h-5 w-5 text-emerald-400" />{current.name}</h3>
            <p className="text-sm text-gray-300">{t(observed ? 'printerSetup.observed' : activated ? 'printerSetup.connectionReady' : 'printerSetup.saved')}</p>
            {probe && !activated && <button type="button" className={button} disabled={busy} onClick={() => void save()}>{t('printerSetup.retryConnection')}</button>}
            {system && mode === 'edge'
              ? supportsEdgeSetup(system.provider, system.kind)
                ? <EdgeConnectionSetup printer={current} system={system} onConnectionObserved={() => setObserved(true)} />
                : <p role="alert" className="text-sm text-amber-200">{t('printerSetup.edgeUnsupported')}</p>
              : system && mode !== 'manual' && !savedAdapter.link && savedAdapter.renderSetup?.({
                printer: current,
                system,
                gates: [],
                spools: [],
                linkConfirmed: current.reports_feed,
                autoConnect: Boolean(saved && mode === 'orca' && savedAdapter.orcaBridge),
                connectionRef: saved && mode === 'orca' && savedAdapter.orcaBridge ? connectionRef : undefined,
                onConnectionObserved: () => setObserved(true),
              })}
            {savedAdapter.link && mode !== 'manual' && <div className="space-y-3 rounded-lg border border-white/10 p-3">
              <p className="text-sm">{t(inventoryLinked ? 'printerSetup.inventoryReady' : 'printerSetup.inventoryIncomplete')}</p>
              {!inventoryLinked && !finishInventory && mode !== 'native' && <button type="button" className={button}
                onClick={() => setFinishInventory(true)}>{t('printerSetup.finishInventory')}</button>}
              {!inventoryLinked && (finishInventory || mode === 'native') && <>
              <p className="text-xs text-gray-400">{t('printerSetup.inventorySafety')}</p>
              {savedAdapter.renderCreateHelp?.()}
              {issuedKey ? <LinkInstructions link={savedAdapter.link}
                baseUrl={window.location.origin + '/api/v1/spool_compat'} apiKey={issuedKey} />
                : <div className="space-y-2.5 rounded-xl border border-purple-400/35 bg-purple-500/10 p-4">
                  <div className="flex items-start gap-2.5">
                    <KeyRound className="mt-0.5 h-4 w-4 shrink-0 text-purple-300" />
                    <div className="min-w-0 space-y-1">
                      <p className="text-sm font-semibold text-white">{t('printerSetup.keyStepTitle')}</p>
                      <p className="text-xs text-gray-200">
                        {t(current.has_api_key ? 'printerSetup.keyExists' : 'printerSetup.keyStepHintNew')}
                      </p>
                    </div>
                  </div>
                  {current.has_api_key ? (
                    <button type="button" className="inline-flex items-center gap-2 rounded-lg bg-purple-600 px-4 py-2 text-sm font-medium text-white hover:bg-purple-500 disabled:opacity-40" disabled={busy} onClick={() => setConfirmKey(true)}>
                      <KeyRound className="h-4 w-4" />{t('printerSetup.replaceKey')}
                    </button>
                  ) : (
                    <button type="button" className="inline-flex items-center gap-2 rounded-lg bg-purple-600 px-4 py-2 text-sm font-medium text-white hover:bg-purple-500 disabled:opacity-40" disabled={busy} onClick={() => void issueKey()}>
                      <KeyRound className="h-4 w-4" />{t('printerSetup.issueKey')}
                    </button>
                  )}
                </div>}
              </>}
              {pluginReady && probe?.connection && <button type="button" className={button} disabled={busy}
                onClick={() => void checkInventory()}>{t('printerSetup.checkInventory')}</button>}
            </div>}
          </> : step === 'batch-review' ? (
            <BatchPrinterReview
              items={batchItems}
              busy={busy}
              probingRef={batchProbingRef}
              onProbeItem={(ref) => void probeBatchItem(ref)}
              onRetrySaveItem={(ref) => void retryBatchSaveItem(ref)}
              onToggleEdit={(ref) => updateBatchItem(ref, (entry) => ({ ...entry, editing: !entry.editing }))}
              onRemoveItem={(ref) => {
                setBatchItems((prev) => prev.filter((entry) => entry.candidate.connectionRef !== ref));
                setSelectedCandidateRefs((prev) => {
                  const next = new Set(prev);
                  next.delete(ref);
                  return next;
                });
              }}
              onUpdateName={(ref, nextName) => updateBatchItem(ref, (entry) => ({ ...entry, name: nextName }))}
              onSwitchToManual={(ref) => updateBatchItem(ref, (entry) => ({
                ...entry,
                route: 'manual',
                probe: null,
                permission: INITIAL_PERMISSION_STATE,
                probeError: null,
              }))}
              onUpdateTopology={(ref, nextTopology) => updateBatchItem(ref, (entry) => {
                const choices = setupTopologiesFor(entry.provider, !entry.probe);
                const choice = choices.find((item) => item.id === nextTopology.choice);
                return {
                  ...entry,
                  topology: nextTopology,
                  provider: choice?.provider ?? entry.provider,
                };
              })}
            />
          ) : step === 'choose' ? (
            addingManual ? (
              <fieldset disabled={busy} className="min-w-0 space-y-4">
                <div>
                  <h3 className="text-base font-semibold text-white">{t('printerSetup.newDevice')}</h3>
                  <p className="mt-1 text-sm text-gray-400">{t('printerSetup.manualStart')}</p>
                </div>
                <div className="space-y-2">
                  <Dropdown label={t('printerSetup.model')} value={modelId || ''} onChange={(value) => {
                    const model = models?.items.find((item) => item.id === Number(value));
                    chooseModel(model);
                  }} options={[...(selectedModel && !models?.items.some((item) => item.id === selectedModel.id) ? [selectedModel] : []),
                    ...(models?.items ?? [])].map((item) => ({ value: item.id, label: item.name }))}
                    placeholder={t('addPrinter.modelPlaceholder')} filterable filterValue={search} onFilterChange={setSearch} />
                  <p className="text-xs text-gray-400">{t('printerSetup.modelHint')}</p>
                  {(installed ?? []).length > 0 && <div className="space-y-1.5 pt-1">
                    <p className="text-xs font-medium text-gray-400">{t('printerSetup.savedModels')}</p>
                    <p className="text-xs text-gray-400">{t('printerSetup.savedModelsHint')}</p>
                    <div className="flex flex-wrap gap-2">{(installed ?? []).map((item) => <button key={item.model}
                      type="button" className={button} onClick={() => { chooseModel(models?.items.find((model) => model.id === item.printer_id)); setModelId(item.printer_id ?? 0);
                        setName(item.model); setProfileIds(item.printer_profile_id ? [item.printer_profile_id] : []); }}>{item.model}</button>)}</div>
                  </div>}
                </div>
                <label className="block text-sm">{t('printerSetup.name')}
                  <input className={control + ' mt-1'} value={name} maxLength={200} required
                    onChange={(event) => setName(event.target.value)} placeholder={t('printerSetup.namePlaceholder')} />
                </label>
                {batchItems.length > 0 && (
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-purple-400/30 bg-purple-500/10 px-3 py-2.5">
                    <span className="text-xs text-purple-100">
                      {t('printerSetup.batch.selectedCount', { count: batchItems.length })}
                    </span>
                    <button
                      type="button"
                      onClick={openQueuedBatchReview}
                      className="rounded-lg bg-purple-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-purple-500"
                    >
                      {t('printerSetup.preview.openQueue', { count: batchItems.length })}
                    </button>
                  </div>
                )}
              </fieldset>
            ) : (
              <fieldset disabled={busy} className="min-w-0 space-y-4">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    {isPageVariant && (
                      <p className="text-[11px] font-semibold uppercase tracking-wider text-purple-300">
                        {t(pluginReady ? 'printerSetup.pageFlow.orcaEyebrow' : 'printerSetup.stepper.printers')}
                      </p>
                    )}
                    <h3 className={isPageVariant ? 'mt-0.5 text-xl font-bold text-white' : 'font-medium'}>
                      {t(isPageVariant && pluginReady ? 'printerSetup.pageFlow.foundTitle' : 'printerSetup.target')}
                    </h3>
                    <p className="mt-1 text-sm text-purple-100/80">
                      {t(isPageVariant && pluginReady ? 'printerSetup.pageFlow.foundSubtitle' : 'printerSetup.description')}
                    </p>
                  </div>
                  {isPageVariant && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => choose()}
                      className="inline-flex items-center gap-1.5 rounded-xl border border-white/20 bg-white/[0.07] px-4 py-2 text-sm font-medium text-white transition hover:border-purple-400/60 hover:bg-purple-500/20 disabled:opacity-40"
                    >
                      <Plus className="h-4 w-4" />
                      {t('printerSetup.newDevice')}
                    </button>
                  )}
                </div>

                {isPageVariant && (
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-white/10 bg-white/[0.04] px-4 py-3 text-xs">
                    <div className="flex flex-wrap items-center gap-2.5 text-purple-100/85">
                      <Wifi className={`h-4 w-4 shrink-0 ${pluginReady ? 'text-emerald-300' : 'text-purple-300/70'}`} />
                      {pluginReady ? (
                        <>
                          <span className="font-semibold text-white">{t('printerSetup.pageFlow.orcaConnected')}</span>
                          <span className="text-white/25" aria-hidden="true">|</span>
                          <span className="text-purple-100/80">
                            {t('printerSetup.pageFlow.orcaSummary', {
                              profiles: newCandidates.length,
                              connections: newCandidates.length,
                            })}
                          </span>
                        </>
                      ) : (
                        <span>{t('printerSetup.pluginUnavailable')}</span>
                      )}
                    </div>
                    {pluginReady && (
                      <button
                        type="button"
                        disabled={loadingConnections}
                        onClick={() => void scan()}
                        className="inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium text-purple-100/85 transition hover:bg-white/10 hover:text-white disabled:opacity-40"
                      >
                        <RefreshCw className={`h-3.5 w-3.5 ${loadingConnections ? 'animate-spin' : ''}`} />
                        {t('printerSetup.pageFlow.refreshShort')}
                      </button>
                    )}
                  </div>
                )}

                {loadingPrinters && <p role="status" className="text-sm text-purple-100/80">{t('printerSetup.loadingPrinters')}</p>}
                {printersFailed && <p role="alert" className="text-sm text-amber-200">
                  {t('printerSetup.listFailed')} <button type="button" className="underline" onClick={() => void reloadPrinters()}>{t('printerSetup.retry')}</button>
                </p>}
                {!isPageVariant && printerChoices.length > 0 && <div className="space-y-3">
                  <p className="text-xs font-medium uppercase tracking-wide text-purple-200/75">{t('printerSetup.yourPrinters')}</p>
                  <div className="space-y-2">
                    {printerChoices.map(({ printer, detail }) => (
                      <button key={printer.id} type="button"
                        aria-label={printer.name + ' — ' + (detail || t('printerSetup.printerNumber', { id: printer.id }))}
                        className={button + ' flex w-full items-center gap-3 text-left'}
                        onClick={() => choose(printer)}>
                        <LayeredPrinterIcon className="h-5 w-5 shrink-0 text-purple-300" />
                        <span className="min-w-0 flex-1 truncate font-medium" title={printer.name}>{printer.name}</span>
                        <span className="max-w-[45%] truncate text-xs text-purple-100/75" title={detail}>
                          {detail || t('printerSetup.printerNumber', { id: printer.id })}
                        </span>
                        <ChevronRight className="h-4 w-4 shrink-0 text-purple-200/70" />
                      </button>
                    ))}
                  </div>
                </div>}
                {pluginReady && <div className="space-y-3">
                  {!isPageVariant && (
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <p className="text-xs font-medium text-gray-400">{t(discoveryReady ? 'printerSetup.discoveryTitle' : 'printerSetup.fromOrca')}</p>
                      <div className="flex items-center gap-2">
                        {newCandidates.length >= 2 && (
                          <button
                            type="button"
                            className="rounded-lg border border-white/20 px-2.5 py-1 text-xs text-gray-200 hover:bg-white/10"
                            onClick={toggleSelectAllCandidates}
                          >
                            {t(allNewSelected ? 'printerSetup.batch.clearSelection' : 'printerSetup.batch.selectAll', { count: newCandidates.length })}
                          </button>
                        )}
                        <button type="button" disabled={loadingConnections} className="rounded p-1 text-gray-400 hover:text-white disabled:opacity-40" onClick={() => void scan()} aria-label={t('printerSetup.refresh')}><RefreshCw className="h-4 w-4" /></button>
                      </div>
                    </div>
                  )}
                  {isPageVariant && newCandidates.length >= 2 && (
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <button
                        type="button"
                        onClick={toggleSelectAllCandidates}
                        className="inline-flex items-center gap-2 text-xs font-medium text-purple-100/85 transition hover:text-white"
                      >
                        <span
                          className={`flex h-4 w-4 items-center justify-center rounded border ${
                            allNewSelected ? 'border-purple-400 bg-purple-600 text-white' : 'border-white/30 bg-white/5'
                          }`}
                        >
                          {allNewSelected && <Check className="h-3 w-3" />}
                        </span>
                        {t(allNewSelected ? 'printerSetup.batch.clearSelection' : 'printerSetup.batch.selectAll', { count: newCandidates.length })}
                      </button>
                      <span className="text-xs text-purple-200/75">
                        {t('printerSetup.batch.selectedCount', { count: selectedCandidateRefs.size })}
                      </span>
                    </div>
                  )}
                  {loadingConnections && <p role="status" className="text-sm text-gray-400">{t(discoveryReady ? 'printerSetup.searchingPrinters' : 'printerSetup.loadingConnections')}</p>}
                  {scanNotice && <p role="status" className="text-sm text-amber-100">{scanNotice}</p>}
                  {newCandidates.length >= 2 ? (
                    <>
                      <div
                        className={isPageVariant ? 'grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4' : 'card-flow'}
                        style={isPageVariant ? undefined : {
                          ['--card-flow-min' as string]: '15.5rem',
                          ['--card-flow-max' as string]: '19rem',
                          ['--card-flow-gap' as string]: '0.75rem',
                        }}
                      >
                        {newCandidates.map((candidate) => {
                          const checked = selectedCandidateRefs.has(candidate.connectionRef);
                          if (isPageVariant) {
                            const hasModel = Boolean(candidate.printerModel);
                            const adapterLabel = candidateAdapter(candidate)?.onboarding?.connectionLabelKey
                              ? t(candidateAdapter(candidate)!.onboarding!.connectionLabelKey)
                              : candidate.provider ?? '';
                            return (
                              <article
                                key={candidate.connectionRef}
                                className={`flex min-w-0 flex-col gap-3 rounded-2xl border p-4 transition-colors ${
                                  checked
                                    ? 'border-purple-400/75 bg-purple-500/15 shadow-lg shadow-purple-500/10'
                                    : 'border-white/15 bg-white/[0.05] hover:border-white/25 hover:bg-white/[0.08]'
                                }`}
                              >
                                <div className="flex items-start justify-between gap-2">
                                  <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-white/15 bg-white/[0.07] text-purple-200">
                                    <LayeredPrinterIcon className="h-5 w-5" />
                                  </div>
                                  <input
                                    type="checkbox"
                                    checked={checked}
                                    onChange={() => toggleCandidateSelection(candidate.connectionRef)}
                                    aria-label={t('printerSetup.batch.selectCandidate', { name: candidate.label })}
                                    className="h-4 w-4 shrink-0 cursor-pointer rounded border-white/30 bg-white/10 accent-purple-500"
                                  />
                                </div>
                                <div className="min-w-0">
                                  <h4 className="truncate text-sm font-bold text-white" title={candidate.label}>{candidate.label}</h4>
                                  <p className="mt-0.5 truncate text-xs text-purple-200/75" title={candidate.printerModel || undefined}>
                                    {candidate.printerModel || t('printerSetup.pageFlow.modelUnknown')}
                                  </p>
                                </div>
                                <span
                                  className={`inline-flex w-fit items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${
                                    hasModel
                                      ? 'border-emerald-400/35 bg-emerald-500/15 text-emerald-200'
                                      : 'border-amber-400/35 bg-amber-500/15 text-amber-200'
                                  }`}
                                >
                                  {hasModel ? <Check className="h-3 w-3" /> : <HelpCircle className="h-3 w-3" />}
                                  {hasModel ? t('printerSetup.pageFlow.modelDetected') : t('printerSetup.pageFlow.specifyModel')}
                                </span>
                                <div className="space-y-1.5 border-t border-white/10 pt-2.5 text-xs text-purple-100/80">
                                  <div className="flex items-center gap-1.5 min-w-0">
                                    <Cpu className="h-3.5 w-3.5 shrink-0 text-purple-300/70" />
                                    <span className="truncate font-medium text-white/90" title={adapterLabel}>{adapterLabel}</span>
                                  </div>
                                  <div className="flex items-center gap-1.5 min-w-0">
                                    <Globe className="h-3.5 w-3.5 shrink-0 text-purple-300/70" />
                                    {/* The plugin keeps the address on the computer; nothing to ask for. */}
                                    <span className="truncate text-purple-200/75">
                                      {t('printerWizard.common.addressKnown')}
                                    </span>
                                  </div>
                                </div>
                                <div className="flex items-start gap-1.5 text-xs text-purple-100/80">
                                  <FileText className="mt-0.5 h-3.5 w-3.5 shrink-0 text-purple-300/70" />
                                  <div className="min-w-0">
                                    <p className="truncate font-medium text-white/90">
                                      {t('printerSetup.pageFlow.profileSingle')}
                                    </p>
                                  </div>
                                </div>
                                <button
                                  type="button"
                                  onClick={() => chooseCandidate(candidate, true)}
                                  className={`mt-auto inline-flex w-fit items-center gap-1.5 rounded-xl px-3.5 py-2 text-xs font-medium transition ${
                                    hasModel
                                      ? 'border border-white/15 bg-white/[0.07] text-white hover:border-purple-400/60 hover:bg-purple-600/30'
                                      : 'bg-purple-600 text-white hover:bg-purple-500'
                                  }`}
                                >
                                  <span>{t(hasModel ? 'printerSetup.pageFlow.editBinding' : 'printerSetup.pageFlow.clarify')}</span>
                                  <ChevronRight className="h-3.5 w-3.5" />
                                </button>
                              </article>
                            );
                          }
                          return (
                            <div
                              key={candidate.connectionRef}
                              className={`flex min-w-0 items-center gap-2.5 rounded-xl border p-2.5 transition-colors ${checked ? 'border-purple-400/70 bg-purple-500/15' : 'border-white/15 bg-white/5'}`}
                            >
                              <input
                                type="checkbox"
                                checked={checked}
                                onChange={() => toggleCandidateSelection(candidate.connectionRef)}
                                aria-label={t('printerSetup.batch.selectCandidate', { name: candidate.label })}
                                className="h-4 w-4 shrink-0 rounded border-white/30 bg-white/10 accent-purple-500"
                              />
                              <button
                                type="button"
                                className="flex min-w-0 flex-1 items-center gap-2.5 rounded-lg p-1 text-left hover:bg-white/5"
                                onClick={() => chooseCandidate(candidate, true)}
                              >
                                <LayeredPrinterIcon className="h-5 w-5 shrink-0 text-purple-300" />
                                <span className="min-w-0 flex-1">
                                  <span className="block truncate text-sm font-medium text-white" title={candidate.label}>{candidate.label}</span>
                                  <span className="block truncate text-xs text-gray-400" title={candidateDetails(candidate)}>{candidateDetails(candidate)}</span>
                                </span>
                                <ChevronRight className="h-4 w-4 shrink-0 text-gray-400" />
                              </button>
                            </div>
                          );
                        })}
                      </div>
                      {isPageVariant && (
                        <div className="flex items-center gap-2 rounded-xl border border-white/10 bg-white/[0.03] px-4 py-2.5 text-xs text-purple-100/80">
                          <Info className="h-4 w-4 shrink-0 text-purple-300/80" />
                          <span>{t('printerSetup.pageFlow.modelHint')}</span>
                        </div>
                      )}
                      {selectedCandidateRefs.size > 0 && (
                        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-white/10 pt-4">
                          <span className="text-xs text-purple-100/85">
                            {t(isPageVariant ? 'printerSetup.pageFlow.toSave' : 'printerSetup.batch.selectedCount', { count: selectedCandidateRefs.size })}
                          </span>
                          <button
                            type="button"
                            onClick={() => openBatchReview()}
                            className="inline-flex items-center gap-1.5 rounded-xl bg-purple-600 px-4 py-2.5 text-sm font-medium text-white shadow-lg shadow-purple-600/25 transition hover:bg-purple-500"
                          >
                            {t(isPageVariant ? 'printerSetup.pageFlow.addSelected' : 'printerSetup.batch.reviewSelected', { count: selectedCandidateRefs.size })}
                            <ArrowRight className="h-4 w-4" />
                          </button>
                        </div>
                      )}
                    </>
                  ) : (
                    newCandidates.map((candidate) => <button key={candidate.connectionRef} type="button"
                      className={button + ' flex w-full items-center gap-3 text-left'} onClick={() => chooseCandidate(candidate, true)}>
                      <LayeredPrinterIcon className="h-5 w-5 shrink-0 text-purple-300" />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate" title={candidate.label}>{candidate.label}</span>
                        <span className="block truncate text-xs text-gray-400" title={candidateDetails(candidate)}>{candidateDetails(candidate)}</span>
                      </span>
                      <ChevronRight className="h-4 w-4 shrink-0 text-gray-400" />
                    </button>)
                  )}
                  {candidates !== null && newCandidates.length === 0 && !scanNotice && !loadingConnections && <p className="text-sm text-gray-400">
                    {t(discoveryReady ? 'printerSetup.noDiscoveredPrinters' : 'printerSetup.noNewConnections')}
                  </p>}
                  {candidates !== null && !loadingConnections && (scanNotice || newCandidates.length === 0) && searchActions}
                </div>}
                {isPageVariant && printerChoices.length > 0 && (
                  <details open={newCandidates.length === 0} className="rounded-xl border border-white/10 bg-white/[0.02] px-4 py-3">
                    <summary className="cursor-pointer select-none text-xs font-medium uppercase tracking-wide text-purple-200/80 hover:text-white">
                      {t('printerSetup.yourPrinters')} ({printerChoices.length})
                    </summary>
                    <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                      {printerChoices.map(({ printer, detail }) => {
                        const sys = printer.material_systems[0];
                        const activeSlots = sys ? sys.slots.filter((s) => s.active && s.displayed !== false).length : 0;
                        return (
                          <button
                            key={printer.id}
                            type="button"
                            aria-label={printer.name + ' — ' + (detail || t('printerSetup.printerNumber', { id: printer.id }))}
                            onClick={() => choose(printer)}
                            className="flex items-center gap-3 rounded-xl border border-white/15 bg-white/[0.04] px-3.5 py-3 text-left transition hover:border-purple-400/50 hover:bg-white/[0.08]"
                          >
                            <LayeredPrinterIcon className="h-5 w-5 shrink-0 text-purple-300" />
                            <span className="min-w-0 flex-1">
                              <span className="block truncate text-sm font-semibold text-white">{printer.name}</span>
                              <span className="block truncate text-xs text-purple-200/75">
                                {sys ? `${sys.name} · ${activeSlots}` : t('myPrinters.noFeedSystem')}
                              </span>
                            </span>
                            <ChevronRight className="h-4 w-4 shrink-0 text-purple-200/70" />
                          </button>
                        );
                      })}
                    </div>
                  </details>
                )}
                {!loadingPrinters && !printersFailed && printers.length === 0 && !pluginReady && <p className="text-sm text-purple-100/80">{t('printerSetup.emptyPrinters')}</p>}
              </fieldset>
            )
          ) : step === 'connection' ? (
            <fieldset disabled={busy} className="min-w-0 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-base font-semibold text-white">{t('printerSetup.stepper.connection')}</h3>
                  <p className="mt-0.5 text-xs text-purple-200">{displayPrinterName}</p>
                </div>
                {targetId > 0 && <span className="rounded-full border border-white/15 bg-white/5 px-2.5 py-1 text-xs text-gray-300">{t('printerSetup.keepExisting', { name: selected?.name ?? name })}</span>}
              </div>

              {currentPermissionState.status !== 'idle' && !(currentPermissionState.status === 'granted' && probe?.ok) && (
                <PermissionStateCard
                  state={currentPermissionState}
                  busy={busy}
                  onContinue={() => void inspect(lastProbeCandidate)}
                  onManualFallback={continueManually}
                />
              )}

              {probe?.ok && (
                <div role="status" className="rounded-xl border border-emerald-400/30 bg-emerald-500/10 p-3 text-sm text-emerald-200">
                  {t(probe.provider === 'happy_hare' ? 'printerSetup.detectedHappyHare' : 'printerSetup.probeConnected', { count: probe.gateCount ?? 0 })}
                  {probe.provider === 'happy_hare' && <p className="mt-1 text-xs text-gray-300">{t('printerSetup.inventoryNext')}</p>}
                  <p className="mt-1 text-xs text-gray-400">{t('printerSetup.readOnly')}</p>
                </div>
              )}

              {octoKlipper && !connectionChosen && (
                <p className="rounded-lg bg-sky-500/10 p-3 text-sm text-sky-100">{t('printerSetup.octoKlipperHint')}</p>
              )}

              {(!existingSystem || existingSystem.provider === 'manual') && !probe && (
                <div className="space-y-2">
                  <Dropdown label={t('printerSetup.connectionType')} value={connectionChosen ? connectionAdapter.id : ''} clearable={false}
                    options={setupAdapters.map((item) => ({ value: item.id, label: t(item.onboarding!.connectionLabelKey) }))}
                    onChange={(value) => {
                      setCustomized(true);
                      const keepFeed = String(value) === connectionAdapter.id;
                      if (!keepFeed) changeProvider(String(value));
                      setConnectionChosen(true);
                      if (!keepFeed && existingSystem && value !== existingSystem.provider) { setEditTopology(true); setTopologyBase(existingSystem); }
                      if (!keepFeed || !connectionChosen) setMode(routeFor(feedAdapterFor(keepFeed ? provider : String(value))));
                    }} />
                  {selectedModel && !otherConnection && (
                    <button type="button" className="text-xs text-gray-400 underline" onClick={() => setOtherConnection(true)}>
                      {t('printerSetup.otherConnection')}
                    </button>
                  )}
                  {connectionChosen && connectionAdapter.onboarding && (
                    <p className="text-xs text-gray-400">{t(connectionAdapter.onboarding.connectionHintKey)}</p>
                  )}
                </div>
              )}

              <div className="space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="text-sm font-medium text-white">{t('printerSetup.route')}</p>
                  {!isPageVariant && connectionChosen && connectionAdapter.onboarding && routeFor(adapter) !== 'manual' && !(routeFor(adapter) === 'edge' && !edgeAvailable) && (
                    <span className="rounded-full border border-emerald-400/30 bg-emerald-500/15 px-2 py-0.5 text-[11px] font-medium text-emerald-200">
                      {t('printerSetup.recommendedRoute')}: {t('printerSetup.routes.' + routeFor(adapter))}
                    </span>
                  )}
                </div>
                <div className={isPageVariant ? 'grid grid-cols-1 gap-3 sm:grid-cols-3' : 'flex flex-wrap gap-2'} role="group" aria-label={t('printerSetup.route')}>
                  {(['manual', ...methods] as const).map((route) => {
                    const isSelected = mode === route;
                    const isRecommended = connectionChosen && connectionAdapter.onboarding && routeFor(adapter) === route && route !== 'manual' && !(route === 'edge' && !edgeAvailable);
                    if (isPageVariant) {
                      const routeHintKey = route === 'manual'
                        ? 'printerSetup.manualHint'
                        : route === 'edge'
                          ? 'printerSetup.edgeHint'
                          : route === 'native'
                            ? 'printerSetup.nativeHint'
                            : 'printerSetup.orcaHint';
                      return (
                        <button
                          key={route}
                          type="button"
                          disabled={route === 'edge' && !edgeAvailable}
                          aria-pressed={isSelected}
                          onClick={() => {
                            setCustomized(true); setMode(route); setProbe(null);
                            if (route !== 'orca') { setConnectionRef(undefined); setPermissionState(INITIAL_PERMISSION_STATE); }
                            setError(null);
                          }}
                          className={`flex flex-col gap-1.5 rounded-2xl border p-4 text-left transition disabled:opacity-40 ${
                            isSelected
                              ? 'border-purple-400 bg-purple-500/20 shadow-lg shadow-purple-500/10'
                              : 'border-white/15 bg-white/[0.04] hover:border-white/25 hover:bg-white/[0.08]'
                          }`}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="text-sm font-semibold text-white">{t('printerSetup.routes.' + route)}</span>
                            <span
                              className={`flex h-4 w-4 shrink-0 items-center justify-center rounded-full border ${
                                isSelected ? 'border-purple-300 bg-purple-500' : 'border-white/30 bg-transparent'
                              }`}
                            >
                              {isSelected && <span className="h-1.5 w-1.5 rounded-full bg-white" />}
                            </span>
                          </div>
                          {isRecommended && (
                            <span className="w-fit rounded-full border border-emerald-400/35 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-medium text-emerald-200">
                              {t('printerSetup.recommendedRoute')}
                            </span>
                          )}
                          <span className="text-xs leading-relaxed text-purple-100/75">{t(routeHintKey)}</span>
                        </button>
                      );
                    }
                    return (
                      <button key={route} type="button"
                        disabled={route === 'edge' && !edgeAvailable}
                        aria-pressed={isSelected}
                        className={button + (isSelected ? ' border-purple-400 bg-purple-500/20 font-medium' : '')}
                        onClick={() => {
                          setCustomized(true); setMode(route); setProbe(null);
                          if (route !== 'orca') { setConnectionRef(undefined); setPermissionState(INITIAL_PERMISSION_STATE); }
                          setError(null);
                        }}>
                        {t('printerSetup.routes.' + route)}
                      </button>
                    );
                  })}
                </div>
                {!isPageVariant && mode === 'manual' && <p className="text-xs text-purple-100/80">{t('printerSetup.manualHint')}</p>}
                {!isPageVariant && mode === 'edge' && <p className="text-xs text-purple-100/80">{t('printerSetup.edgeHint')}</p>}
                {mode === 'edge' && edgeNodes && !hasEdgeNode && (
                  <p className="rounded-lg bg-amber-500/10 p-2.5 text-xs text-amber-100">
                    {t('printerSetup.edgeNeedsInstall')}{' '}
                    <a className="underline" href="/download/edge#edge-install" target="_blank" rel="noreferrer">{t('printerSetup.edgeInstallLink')}</a>
                  </p>
                )}
                {!isPageVariant && mode === 'native' && <p className="text-xs text-purple-100/80">{t('printerSetup.nativeHint')}</p>}
              </div>

              {mode === 'orca' && adapter.onboarding?.orcaProbe && !probe?.ok && (
                <div className="space-y-2.5 rounded-xl border border-white/10 bg-white/[0.03] p-3.5">
                  {!pluginReady ? (
                    <p className="text-sm text-amber-200">{t('printerSetup.pluginUnavailable')}</p>
                  ) : (
                    <>
                      <p className="text-xs text-gray-300">{t('printerSetup.orcaHint')}</p>
                      {!hideSetupCandidates && loadingConnections && <p role="status" className="text-xs text-gray-400">{t(discoveryReady ? 'printerSetup.searchingPrinters' : 'printerSetup.loadingConnections')}</p>}
                      {!hideSetupCandidates && scanNotice && <p role="status" className="text-xs text-amber-100">{scanNotice}</p>}
                      {visibleSetupCandidates.map((candidate) => (
                        <button key={candidate.connectionRef} type="button"
                          aria-pressed={connectionRef === candidate.connectionRef}
                          className={button + ' w-full break-words text-left' + (connectionRef === candidate.connectionRef ? ' border-purple-400 bg-purple-500/20' : '')}
                          onClick={() => chooseCandidate(candidate)}>
                          <span className="block">{candidate.label}</span>
                          <span className="block text-xs text-gray-400">{candidateDetails(candidate)}</span>
                        </button>
                      ))}
                      {!hideSetupCandidates && candidates !== null && visibleSetupCandidates.length === 0 && !scanNotice && !loadingConnections && (
                        <p className="text-xs text-gray-400">{t('printerSetup.noConnections')}</p>
                      )}
                      <div className="flex flex-wrap gap-2">
                        <button type="button" className={button} disabled={busy} onClick={() => void inspect()}>{t('printerSetup.enterAddress')}</button>
                        <button type="button" disabled={loadingConnections} className={button} onClick={() => void scan()} aria-label={t('printerSetup.refresh')}><RefreshCw className="h-4 w-4" /></button>
                      </div>
                      {!hideSetupCandidates && scanNotice && searchActions}
                    </>
                  )}
                </div>
              )}

              {pluginReady && !probe?.ok && !(mode === 'orca' && adapter.onboarding?.orcaProbe) && visibleSetupCandidates.length > 0 && (
                <div className="space-y-2">
                  {visibleSetupCandidates.map((candidate) => (
                    <button key={candidate.connectionRef} type="button"
                      aria-pressed={connectionRef === candidate.connectionRef}
                      className={button + ' w-full text-left' + (connectionRef === candidate.connectionRef ? ' border-purple-400 bg-purple-500/20' : '')}
                      onClick={() => chooseCandidate(candidate)}>
                      <span className="block truncate">{candidate.label}</span>
                      <span className="block truncate text-xs text-gray-400">{candidateDetails(candidate)}</span>
                    </button>
                  ))}
                </div>
              )}
            </fieldset>
          ) : step === 'feed' ? (
            <fieldset disabled={busy} className="min-w-0 space-y-4">
              <div>
                <h3 className="text-base font-semibold text-white">{t('printerSetup.stepper.feed')}</h3>
                <p className="mt-0.5 text-xs text-purple-200">{displayPrinterName}</p>
              </div>
              {probe?.ok && probe.provider === 'happy_hare' ? (
                <div role="status" className="rounded-xl border border-emerald-400/30 bg-emerald-500/10 p-4 text-sm text-emerald-200">
                  {t('printerSetup.detectedHappyHare', { count: probe.gateCount ?? 0 })}
                  <p className="mt-1 text-xs text-gray-300">{t('printerSetup.inventoryNext')}</p>
                </div>
              ) : existingSystem && !editTopology && provider === existingSystem.provider ? (
                <div className="space-y-3 rounded-xl border border-white/10 bg-white/[0.03] p-4">
                  <p className="text-sm text-gray-200">{previewFeedLabel}</p>
                  <button type="button" className={button} onClick={() => {
                    setTopology(topologyFromSystem(topologies, existingSystem)); setEditTopology(true); setTopologyBase(existingSystem);
                  }}>{t('printerSetup.feed.edit')}</button>
                </div>
              ) : (
                <div className="space-y-3 rounded-xl border border-white/10 bg-white/[0.03] p-4">
                  <TopologyEditor choices={topologies} value={topology} onChange={changeTopology}
                    heldExtras={existingSystem?.slots.filter((slot) => slot.displayed !== false).map((slot) => slot.provider_index)} />
                  {adapter.onboarding?.connectionProvider && <p className="text-xs text-gray-400">{t(adapter.onboarding.connectionHintKey)}</p>}
                  <p className="text-xs text-gray-400">{t('printerSetup.feed.manualHint')}</p>
                </div>
              )}
            </fieldset>
          ) : (
            <div className="space-y-4">
              {pending && <p role="status" className="rounded-lg bg-amber-500/10 p-3 text-sm text-amber-200">{t('printerSetup.resume')}</p>}
              <div>
                <p className="text-xs font-medium uppercase tracking-wide text-purple-300">{t('printerSetup.batch.eyebrow')}</p>
                <h3 className="mt-0.5 text-lg font-semibold text-white">{t('printerSetup.batch.reviewTitle')}</h3>
                <p className="mt-0.5 text-sm text-gray-400">{t('printerSetup.batch.reviewSubtitle')}</p>
              </div>
              <article className="space-y-4 rounded-xl border border-white/15 bg-white/5 p-4">
                <div className="flex items-start gap-3">
                  <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-purple-400/25 bg-purple-500/15 text-purple-200">
                    <LayeredPrinterIcon className="h-5 w-5" />
                  </div>
                  <div className="min-w-0 flex-1">
                    <h4 className="truncate text-base font-semibold text-white" title={displayPrinterName}>{displayPrinterName}</h4>
                    {(selectedModel?.name ?? modelDetail?.name) && (
                      <p className="truncate text-xs text-gray-400">{selectedModel?.name ?? modelDetail?.name}</p>
                    )}
                  </div>
                </div>
                <ul className="space-y-2 text-sm">
                  <li className="flex items-start gap-2">
                    {probe?.ok || mode !== 'manual' ? (
                      <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
                    ) : (
                      <Clock className="mt-0.5 h-4 w-4 shrink-0 text-gray-400" />
                    )}
                    <span className="text-gray-200">
                      {t('printerSetup.preview.routeLine', {
                        value: probe?.ok
                          ? t('printerSetup.batch.connectionVerified')
                          : mode === 'manual'
                            ? t('printerSetup.batch.connectLater')
                            : t(`printerSetup.routes.${mode}`),
                      })}
                    </span>
                  </li>
                  <li className="flex items-start gap-2">
                    <Box className="mt-0.5 h-4 w-4 shrink-0 text-gray-400" />
                    <span className="text-gray-200">{t('printerSetup.preview.feedLine', { value: previewFeedLabel })}</span>
                  </li>
                  <li className="flex items-start gap-2">
                    <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-purple-300" />
                    <span className="text-gray-300">
                      {targetId > 0
                        ? t('printerSetup.preview.mappingExisting', { name: displayPrinterName })
                        : t('printerSetup.batch.mappingNewCard', { name: displayPrinterName })}
                    </span>
                  </li>
                </ul>
                {!pending && (
                  <div className="flex flex-wrap gap-2 border-t border-white/10 pt-3">
                    <button type="button" disabled={busy} onClick={() => setStep('connection')} className={button}>
                      {t('printerSetup.stepper.connection')}
                    </button>
                    <button type="button" disabled={busy} onClick={() => setStep('feed')} className={button}>
                      {t('printerSetup.stepper.feed')}
                    </button>
                    {!targetId && !physicalPrinter && (
                      <button
                        type="button"
                        disabled={busy || !name.trim()}
                        onClick={() => { queueCurrentAndAddAnother(); setAddingManual(true); setStep('choose'); }}
                        className="ml-auto inline-flex items-center gap-1.5 rounded-lg border border-purple-400/40 bg-purple-500/10 px-3 py-2 text-xs font-medium text-purple-100 hover:bg-purple-500/20 disabled:opacity-40"
                      >
                        <Plus className="h-3.5 w-3.5" />
                        {t('printerSetup.preview.queueAnother')}
                      </button>
                    )}
                  </div>
                )}
              </article>
            </div>
          )}
          {busy && <p role="status" className="flex items-center gap-2 text-sm text-purple-200"><Loader2 className="h-4 w-4 animate-spin" />{t('printerSetup.working')}</p>}
          {error && <p role="alert" className="rounded-lg bg-rose-500/10 p-3 text-sm text-rose-300">{error}</p>}
        </div>
        <div className="flex shrink-0 flex-wrap justify-end gap-3 border-t border-white/10 px-6 py-4 sm:px-8">
          {!isPageVariant && !current && step === 'choose' && !addingManual && <button type="button" disabled={busy} className={button + ' mr-auto flex items-center justify-center gap-2 border-purple-400/50 bg-purple-500/10'} onClick={() => choose()}>
            <Plus className="h-4 w-4" />{t('printerSetup.newDevice')}
          </button>}
          {!current && ((step === 'choose' && addingManual) || step === 'feed' || step === 'review' || (step === 'connection' && !physicalPrinter) || (step === 'batch-review' && !batchAllSaved)) && !pending && (
            <button type="button" disabled={busy || Boolean(batchProbingRef)} className={button + ' mr-auto flex items-center gap-1'} onClick={back}>
              <ArrowLeft className="h-4 w-4" />{t('printerSetup.back')}
            </button>
          )}
          {(current || (!isPageVariant && step === 'choose' && !addingManual) || (!isPageVariant && physicalPrinter && step === 'connection') || pending || (step === 'batch-review' && batchAllSaved)) && (
            <button type="button" disabled={busy} className={button + (step === 'batch-review' && batchAllSaved ? ' bg-purple-600' : '')} onClick={close}>
              {t(current || (step === 'batch-review' && batchAllSaved) ? 'presetSlots.newSystem.done' : 'common.cancel')}
            </button>
          )}
          {!current && ((step === 'choose' && addingManual) || step === 'connection' || step === 'feed') && (
            <button
              type="submit"
              disabled={busy || (step === 'choose' ? !canAdvanceFromChoose : step === 'connection' ? !canAdvanceFromConnection : !canAdvanceFromFeed)}
              className={primaryButton + ' flex items-center gap-1.5'}
            >
              {t('printerSetup.stepper.next')}<ArrowRight className="h-4 w-4" />
            </button>
          )}
          {!current && step === 'review' && (
            <button type="submit" disabled={busy || (!pending && !valid)} className={primaryButton + ' flex items-center gap-1.5'}>
              <Check className="h-4 w-4" />{t(submitLabel)}
            </button>
          )}
          {!current && step === 'batch-review' && !batchAllSaved && (
            <button type="submit" disabled={busy || Boolean(batchProbingRef) || batchUnsavedCount === 0} className={primaryButton + ' flex items-center gap-1.5'}>
              <Check className="h-4 w-4" />{t('printerSetup.batch.saveAll', { count: batchUnsavedCount })}
            </button>
          )}
        </div>
      </form>
    </div>
  );

  const confirmKeyModal = (
    <ConfirmModal isOpen={confirmKey} onClose={() => { if (!busy) setConfirmKey(false); }}
      onConfirm={() => void issueKey()} isLoading={busy} title={t('printerSetup.replaceKey')}
      message={t('printerSetup.replaceKeyConfirm')} confirmText={t('printerSetup.replaceKey')} />
  );

  if (isPageVariant) {
    return (
      <div className="space-y-4">
        <nav aria-label="Breadcrumb" className="flex items-center gap-1.5 text-xs text-purple-200/75">
          <span>{t('printerSetup.pageFlow.breadcrumbProfile')}</span>
          <ChevronRight className="h-3 w-3 opacity-60" />
          <button
            type="button"
            disabled={busy}
            onClick={close}
            className="transition hover:text-white disabled:opacity-40"
          >
            {t('printerSetup.pageFlow.breadcrumbPrinters')}
          </button>
          <ChevronRight className="h-3 w-3 opacity-60" />
          <span className="text-purple-100">{t('printerSetup.pageFlow.breadcrumbSetup')}</span>
        </nav>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 id="printer-setup-title" className="text-2xl font-bold tracking-tight text-white">
              {t(physicalPrinter ? 'printerSetup.connectionSettings' : 'printerSetup.pageFlow.pageTitle')}
            </h2>
            <p className="mt-1 text-sm text-purple-100/75">
              {t('printerSetup.pageFlow.pageSubtitle')}
            </p>
          </div>
          <button
            type="button"
            disabled={busy}
            onClick={close}
            className="inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-xs font-medium text-purple-100/85 transition hover:bg-white/10 hover:text-white disabled:opacity-40"
          >
            <Save className="h-3.5 w-3.5" />
            {t(current || (step === 'batch-review' && batchAllSaved) ? 'presetSlots.newSystem.done' : 'printerSetup.pageFlow.continueLater')}
          </button>
        </div>
        {wizardCard}
        <div className="flex flex-wrap items-center justify-between gap-2 px-1 text-xs text-purple-200/70">
          <span className="inline-flex items-center gap-1.5">
            <ShieldCheck className="h-3.5 w-3.5 text-purple-300/80" />
            {t('printerSetup.pageFlow.autoSaveNote')}
          </span>
          <a
            href="/wiki/articles/printer-feed-guide"
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1.5 text-purple-200/80 transition hover:text-white"
          >
            <span>{t('printerSetup.pageFlow.howConnectionWorks')}</span>
            <HelpCircle className="h-3.5 w-3.5" />
          </a>
        </div>
        {confirmKeyModal}
      </div>
    );
  }

  return <ModalOverlay onClose={close} suspended={localDialogOpen} closeOnOverlayClick={!busy && !confirmKey} closeOnEscape={!busy && !confirmKey}>
    {wizardCard}
    {confirmKeyModal}
  </ModalOverlay>;
}
