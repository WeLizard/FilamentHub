import { BridgeConnectionStatus, BridgeSetup, CreationGuide } from './OctoPrintViews';
import { ordinaryTopologies } from './topology';
import type { FeedAdapter } from './types';

export const octoprintAdapter: FeedAdapter = {
  id: 'octoprint',
  onboarding: {
    connectionProviders: ['octoprint'],
    connectionLabelKey: 'printerSetup.connections.octoprint',
    connectionHintKey: 'printerSetup.connections.octoprintHint',
    methods: ['native'],
    topologies: ordinaryTopologies,
  },
  labelKey: 'presetSlots.feedSystem.octoprint',
  fixedSlots: null,
  alwaysCollapsible: true,
  // Manual/tool routing selects a feed path; it does not observe physical presence.
  capabilities: ['read', 'write', 'spool_identity', 'consumption'],
  contactMode: 'periodic',
  // Bridge heartbeats are 120s +/-20%; allow network/scheduling headroom too.
  contactFreshness: { activeMs: 180_000, inactiveMs: 300_000 },
  slotCountLabelKey: 'presetSlots.octoprint.slotCount',
  slotCountSummaryKey: 'presetSlots.gates',
  link: null,
  renderCreateHelp: () => <CreationGuide />,
  renderSettings: (context) => <BridgeConnectionStatus {...context} />,
  renderSetup: (context) => <BridgeSetup key={[context.printer.id, context.system.id].join(':')} {...context} />,
};
