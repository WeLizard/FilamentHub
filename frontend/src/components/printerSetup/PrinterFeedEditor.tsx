import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { physicalPrintersAPI, type MaterialSystem, type PhysicalPrinter } from '../../api/client';
import { apiErrorDetail } from '../../utils/apiErrorDetail';
import { translateApiError } from '../../utils/translateApiError';
import { feedAdapterFor } from '../presetSlots/adapters';
import { toast } from '../Toast';
import {
  buildSlotsForFeed, draftFromPhysicalPrinter, FEED_KIND_META, materialSystemUpdate,
  type OnboardingFeedKind,
} from './onboardingTypes';
import { FeedTopologyModal } from './PrinterOnboardingModals';

interface PrinterFeedEditorProps {
  printer: PhysicalPrinter;
  system: MaterialSystem | undefined;
  onClose: () => void;
}

export function PrinterFeedEditor({ printer, system: sys, onClose }: PrinterFeedEditorProps) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  // A card can belong to the second or a later system of the printer.
  const draft = draftFromPhysicalPrinter({ ...printer, material_systems: sys ? [sys] : [] });

  const handleApplyTopology = async ({
    feedKind,
    slotCount,
    hasExternalSlot,
  }: {
    feedKind: OnboardingFeedKind;
    slotCount: number;
    hasExternalSlot: boolean;
  }) => {
    const newSlots = buildSlotsForFeed(feedKind, slotCount, hasExternalSlot);
    const currentProvider = sys?.provider ?? 'manual';
    const provider =
      feedKind === 'ams'
        ? 'bambu'
        : feedKind === 'happy_hare'
          ? 'happy_hare'
          : feedKind === 'cfs'
            ? 'creality'
            : feedKind === 'ace' || feedKind === 'anycubic_built_in'
              ? 'anycubic'
              : currentProvider;
    const kind =
      feedKind === 'single'
        ? 'direct_feed'
        : feedKind === 'ams'
          ? 'ams'
          : feedKind === 'multi_tool'
            ? 'multi_tool'
            : 'mmu';
    try {
      const slotsPayload = newSlots.map((s, idx) => ({
        provider_index: s.providerIndex,
        kind: s.kind,
        label:
          provider === 'bambu' && s.kind === 'slot'
            ? `AMS 1 · ${idx + 1}`
            : s.kind === 'external'
              ? 'External spool'
              : s.kind === 'bypass'
                ? 'Bypass'
                : s.label,
      }));
      const feed = { name: t(FEED_KIND_META[feedKind].titleKey), provider, kind, slots: slotsPayload };
      // The connection belongs to the owner. Workshop members edit only the feed.
      let updated: PhysicalPrinter;
      if (sys) {
        const update = materialSystemUpdate(sys, feed);
        updated = printer.is_mine === false
          ? await physicalPrintersAPI.updateSystem(printer.id, sys.id, update.material_system_update)
          : await physicalPrintersAPI.setupConnection(printer.id, update);
      } else {
        const system = { ...feed, capabilities: [...feedAdapterFor(provider).capabilities] };
        updated = printer.is_mine === false
          ? await physicalPrintersAPI.createSystem(printer.id, system)
          : await physicalPrintersAPI.setupConnection(printer.id, { material_system: system });
      }
      queryClient.setQueryData(['physical-printer-detail', printer.id], updated);
      await queryClient.invalidateQueries({ queryKey: ['physical-printers'] });
      toast.success(t('printerWorkspace.toast.feedSaved'));
    } catch (err) {
      toast.error(translateApiError(t, apiErrorDetail(err), t('printerWizard.toast.feedUpdateFailed')));
      void queryClient.invalidateQueries({ queryKey: ['physical-printer-detail', printer.id] });
      void queryClient.invalidateQueries({ queryKey: ['physical-printers'] });
    }
  };

  return <FeedTopologyModal draft={draft} onClose={onClose} onApply={handleApplyTopology} />;
}
