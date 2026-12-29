import {
  configureLanBridgeInPlugin,
  requestProfileLanObservationRefresh,
} from '../../../utils/pluginBridge';
import type { FeedAdapter } from './types';
import { LanBridgeSetup } from './LanBridgeSetup';
import { anycubicTopologies } from './anycubicTopology';
import type { LanBridgeRoute } from './useLanBridgeLink';

// The plugin takes the printer's address from its connection settings in
// OrcaSlicer, or the one the person typed, and asks the printer itself for the
// rest in LAN mode.
const ROUTE: LanBridgeRoute = {
  provider: 'anycubic',
  capability: 'anycubic-lan-bridge',
  textKey: 'anycubic',
  // Looked up when used, like every other call into the plugin bridge.
  configure: (...args) => configureLanBridgeInPlugin('anycubic', ...args),
  refresh: (...args) => requestProfileLanObservationRefresh('anycubic', ...args),
};

// Anycubic Kobra 3, S1 and X in LAN mode, read by the plugin while OrcaSlicer
// is open or by FH Edge: the printer reports the job and the slots of its ACE
// units or of the Kobra X built-in feeder with material, colour and what is
// left. It names no spool, and neither reader sends it anything or counts
// usage yet, so an assignment is saved on the site only.
export const anycubicAdapter: FeedAdapter = {
  id: 'anycubic',
  onboarding: {
    connectionProviders: ['anycubic'],
    connectionLabelKey: 'printerSetup.connections.anycubic',
    connectionHintKey: 'printerSetup.connections.anycubicHint',
    methods: ['orca', 'edge'],
    matchesModel: (model) => /^anycubic$/i.test(model.manufacturer?.trim() ?? ''),
    topologies: anycubicTopologies,
  },
  labelKey: 'presetSlots.feedSystem.anycubic',
  fixedSlots: null,
  capabilities: ['read', 'presence'],
  supportsEdge: true,
  edgeKinds: ['mmu', 'direct_feed'],
  orcaBridge: true,
  link: null,
  lanBridge: ROUTE,
  renderSetup: (context) => <LanBridgeSetup route={ROUTE} {...context} />,
};
