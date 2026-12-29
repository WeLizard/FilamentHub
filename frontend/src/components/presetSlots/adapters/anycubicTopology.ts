import type { FeedTopologyChoice } from './types';

const ACE_SLOTS = 4;
const MAX_ACE_SLOTS = 16;
// The Kobra X reports its built-in feeder apart from ACE units; the plugin
// numbers its four slots after all ACE slots.
const BUILT_IN_FIRST_SLOT = MAX_ACE_SLOTS;

export const anycubicTopologies: FeedTopologyChoice[] = [
  { id: 'ace', labelKey: 'printerSetup.feed.anycubicAce', kind: 'mmu',
    count: { labelKey: 'printerSetup.feed.anycubicAceSlots', initial: ACE_SLOTS, max: MAX_ACE_SLOTS },
    slots: (count) => Array.from({ length: count }, (_, provider_index) => ({ provider_index, kind: 'slot' })),
    extras: [{ labelKey: 'printerSetup.feed.external', index: 255, kind: 'external', checked: true }] },
  { id: 'built_in', labelKey: 'printerSetup.feed.anycubicBuiltIn', kind: 'mmu',
    slots: () => Array.from({ length: ACE_SLOTS }, (_, index) => ({
      provider_index: BUILT_IN_FIRST_SLOT + index, kind: 'slot', label: `Built-in slot ${index + 1}`,
    })),
    extras: [{ labelKey: 'printerSetup.feed.external', index: 255, kind: 'external' }] },
  { id: 'single', labelKey: 'printerSetup.feed.anycubicSingle', kind: 'direct_feed',
    slots: () => [{ provider_index: 255, kind: 'external' }] },
];
