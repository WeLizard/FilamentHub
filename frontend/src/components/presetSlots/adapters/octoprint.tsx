import { OwnerKeepsNote } from '../../printerSetup/OwnerKeepsNote';
import { BridgeConnectionStatus, BridgeSetup, CreationGuide } from './OctoPrintViews';
import { ordinaryTopologies } from './topology';
import type { FeedAdapter } from './types';

export const octoprintAdapter: FeedAdapter = {
  id: 'octoprint',
  ownerOnlyConnection: true,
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
  // Only the owner can query or manage the native bridge. Shared contact
  // information and slots come from the printer card itself.
  renderSettings: (context) => context.printer.is_mine === false
    ? null
    : <BridgeConnectionStatus {...context} />,
  renderSetup: (context) => context.printer.is_mine === false
    ? <div className="mb-3"><OwnerKeepsNote kind="connection" owner={context.printer.owner_name} /></div>
    : <BridgeSetup key={[context.printer.id, context.system.id].join(':')} {...context} />,
};
