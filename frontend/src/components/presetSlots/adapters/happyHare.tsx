import { requestHappyHareSlotAssignment } from '../../../utils/pluginBridge';
import { HappyHareActions, HappyHareCreationGuide, HappyHareSetup, HostnameField } from './HappyHareViews';
import type { FeedAdapter } from './types';

export const happyHareAdapter: FeedAdapter = {
  id: 'happy_hare',
  onboarding: {
    connectionProvider: 'manual',
    connectionLabelKey: 'printerSetup.connections.moonraker',
    connectionHintKey: 'printerSetup.connections.happyHareHint',
    methods: ['native', 'orca', 'edge'],
    orcaProbe: true,
    topologies: [{ id: 'gates', labelKey: 'presetSlots.feedSystem.happy_hare', kind: 'mmu',
      count: { labelKey: 'printerSetup.feed.gateCount', initial: 4, max: 256 },
      slots: (count) => Array.from({ length: count }, (_, provider_index) => ({ provider_index, kind: 'gate' })),
      extras: [{ labelKey: 'printerSetup.feed.bypass', index: 1023, kind: 'bypass' }] }],
  },
  labelKey: 'presetSlots.feedSystem.happy_hare',
  fixedSlots: null,
  topologyFromProvider: true,
  supportsEdge: true,
  capabilities: ['read', 'write', 'presence', 'spool_identity', 'consumption', 'local_command'],
  link: {
    hintKey: 'presetSlots.happyHare.linkHint',
    snippet: (baseUrl, apiKey) => `[spoolman]
server: ${baseUrl}/${apiKey}`,
  },
  deliverAssignment: async ({ printer, system, slot }) => {
    const result = await requestHappyHareSlotAssignment(printer.id, system.id, {
      materialSlotId: slot.id,
      providerIndex: slot.provider_index,
      assignmentRevision: slot.assignment_revision,
      desired: slot.assignment ? {
        presetId: slot.assignment.preset_id,
        spoolId: slot.assignment.spool_id,
        sourceTs: slot.assignment.source_ts,
      } : null,
    });
    if (result.ok && result.applied && result.observationUploaded) {
      return { status: 'delivered' };
    }
    if (result.code === 'physical_clear_unsupported') {
      return { status: 'unsupported', code: result.code };
    }
    return {
      status: 'saved_only',
      code: result.code,
      physicallyApplied: result.applied === true,
    };
  },
  renderCreateHelp: () => <HappyHareCreationGuide />,
  renderSettings: ({ printer }) => <HostnameField printer={printer} />,
  renderActions: (context) => <HappyHareActions {...context} />,
  renderSetup: (context) => <HappyHareSetup {...context} />,
};
