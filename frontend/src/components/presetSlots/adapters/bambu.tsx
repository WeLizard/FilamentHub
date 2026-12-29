import { requestBambuSlotAssignment } from '../../../utils/pluginBridge';
import { BambuCreateHelp, BambuMaterialActions, BambuSetup } from './BambuViews';
import type { FeedAdapter } from './types';

export const bambuAdapter: FeedAdapter = {
  id: 'bambu',
  onboarding: {
    connectionProviders: ['bambu'],
    connectionLabelKey: 'printerSetup.connections.bambu',
    connectionHintKey: 'printerSetup.connections.bambuHint',
    methods: ['orca', 'edge'],
    matchesModel: (model) => /^(bambu|bambulab|bambu lab)$/i.test(model.manufacturer?.trim() ?? ''),
    topologies: [
      { id: 'external', labelKey: 'printerSetup.feed.noAms', kind: 'direct_feed',
        slots: () => [{ provider_index: 255, kind: 'external' }],
        extras: [{ labelKey: 'printerSetup.feed.secondExternal', index: 254, kind: 'external' }] },
      { id: 'ams', labelKey: 'printerSetup.feed.ams', kind: 'mmu',
        count: { labelKey: 'printerSetup.feed.amsSlots', initial: 4, max: 252 },
        slots: (count) => Array.from({ length: count }, (_, provider_index) => ({ provider_index, kind: 'slot' })),
        extras: [{ labelKey: 'printerSetup.feed.external', index: 255, kind: 'external', checked: true },
          { labelKey: 'printerSetup.feed.secondExternal', index: 254, kind: 'external' }] },
    ],
  },
  labelKey: 'printerSetup.connections.bambu',
  fixedSlots: null,
  topologyFromProvider: true,
  capabilities: ['read', 'write', 'presence'],
  // FH Edge reads the same printer report over the LAN; setting a slot's
  // material still goes through OrcaSlicer.
  supportsEdge: true,
  edgeKinds: ['mmu', 'direct_feed'],
  link: null,
  deliverAssignment: async ({ printer, system, slot }) => {
    const result = await requestBambuSlotAssignment(printer.id, system.id, {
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
  renderCreateHelp: () => <BambuCreateHelp />,
  renderActions: (context) => <BambuMaterialActions {...context} />,
  orcaBridge: true,
  renderSetup: (context) => <BambuSetup {...context} />,
};
