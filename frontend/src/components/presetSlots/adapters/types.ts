import type { ReactNode } from 'react';
import type {
  GateState,
  MaterialSlot,
  MaterialSystem,
  PhysicalPrinter,
  PhysicalPrinterConnector,
  UserSpool,
} from '../../../api/client';
import type { DeviceContactFreshness, DeviceContactMode } from '../../../utils/deviceLink';
import type { Printer as CatalogPrinter } from '../../../types/api';
import type { LanBridgeRoute } from './useLanBridgeLink';

export type PrinterConnectionMethod = 'orca' | 'edge' | 'native';
export interface FeedTopologyChoice {
  id: string;
  /** Owning feed adapter when several systems share a connection. */
  provider?: string;
  labelKey: string;
  kind: string;
  count?: { labelKey: string; initial: number; max: number };
  extras?: Array<{ labelKey: string; index: number; kind: string; checked?: boolean }>;
  slots: (count: number) => Array<{ provider_index: number; kind: string; label?: string }>;
}

export interface AdapterOnboarding {
  connectionProviders?: string[];
  /** Reuse this adapter's connection instead of offering a competing entry. */
  connectionProvider?: string;
  connectionLabelKey: string;
  connectionHintKey: string;
  methods: PrinterConnectionMethod[];
  orcaProbe?: boolean;
  /** Matching suggests a path, never proves a device identity or installed hardware. */
  matchesModel?: (model: CatalogPrinter) => boolean;
  topologies: FeedTopologyChoice[];
}

export type FeedAdapterCapability =
  | 'read'
  | 'write'
  | 'presence'
  | 'spool_identity'
  | 'consumption'
  | 'local_command';

export interface AdapterViewContext {
  printer: PhysicalPrinter;
  system: MaterialSystem;
  gates: GateState[];
  spools: UserSpool[];
  linkConfirmed: boolean;
  /** Start the adapter's local pairing once after a just-saved wizard step. */
  autoConnect?: boolean;
  /** Opaque local-shell selection used to preselect a discovered device. */
  connectionRef?: string;
  /** Address the person typed for a printer OrcaSlicer does not know; for the plugin only. */
  address?: string;
  /** The plugin has linked the printer by `address` and remembers it from now on. */
  onAddressLinked?: (address: string) => void;
  /** Notify the wizard when the first authenticated printer snapshot exists. */
  onConnectionObserved?: () => void;
  recovery?: {
    connector: PhysicalPrinterConnector;
    code: string;
    expiresAt: string;
  };
  onRecoveryConsumed?: (connectorId: number, code: string) => void;
}

export interface FeedAdapterLink {
  /** Locale key telling where this address goes on the printer. */
  hintKey: string;
  /** What a person copies: a config block, a bare address, whatever fits. */
  snippet: (baseUrl: string, apiKey: string) => string;
  /** Providers supporting a separate secret keep it out of URLs and access logs. */
  apiKeyHeader?: string;
}

export type MaterialDeliveryStatus = 'delivered' | 'saved_only' | 'unsupported';

export interface MaterialDeliveryResult {
  status: MaterialDeliveryStatus;
  code?: string | null;
  /** The physical change completed but its mandatory observation upload failed. */
  physicallyApplied?: boolean;
}

export interface AssignmentCommitContext {
  printer: PhysicalPrinter;
  system: MaterialSystem;
  slot: MaterialSlot;
}

export interface FeedAdapter {
  /** Stored on the system as its provider. */
  id: string;
  onboarding?: AdapterOnboarding;
  /** Locale key for the name a person picks in the list. */
  labelKey: string;
  /** Systems with a fixed shape do not ask how many slots they have. */
  fixedSlots: number | null;
  /** Dynamic providers create no guessed slots; the first snapshot supplies them. */
  topologyFromProvider?: boolean;
  /** Provider UI remains useful to collapse even when the system has one slot. */
  alwaysCollapsible?: boolean;
  /** Capabilities provided by this integration path, not hoped-for future features. */
  capabilities: FeedAdapterCapability[];
  /** This provider has an implemented Edge setup path, not merely read capability. */
  supportsEdge?: boolean;
  /** Through OrcaSlicer this provider links by a pairing code right after the card is saved. */
  orcaBridge?: boolean;
  /** A shared card opens the feed editor directly, without setting up a connection. */
  ownerOnlyConnection?: boolean;
  /** How the plugin links this provider over the local network, for the wizard's own guide. */
  lanBridge?: LanBridgeRoute;
  edgeKinds?: string[];
  /** Whether silence between provider requests is expected. */
  contactMode?: DeviceContactMode;
  /** Link freshness must allow for this provider's normal heartbeat and jitter. */
  contactFreshness?: DeviceContactFreshness;
  /** Provider-specific wording for the topology field and its saved summary. */
  slotCountLabelKey?: string;
  slotCountSummaryKey?: string;
  /** How the printer is pointed at us; null when nothing is linked at all. */
  link: FeedAdapterLink | null;
  /**
   * Best-effort immediate delivery of one already committed server assignment.
   * Null when this connection has nothing to deliver to from here.
   */
  deliverAssignment?: (context: AssignmentCommitContext) => Promise<MaterialDeliveryResult | null>;
  /** Provider-specific guidance shown while its system is being created. */
  renderCreateHelp?: () => ReactNode;
  /** Extra controls this system needs and no other one does. */
  renderSettings?: (context: AdapterViewContext) => ReactNode;
  /** Compact provider actions placed with the system-level controls. */
  renderActions?: (context: AdapterViewContext) => ReactNode;
  /** Steps left before the data starts arriving. */
  renderSetup?: (context: AdapterViewContext) => ReactNode;
}
