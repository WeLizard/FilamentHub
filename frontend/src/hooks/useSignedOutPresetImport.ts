import { useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { toast } from '../components/Toast';
import {
  importPresetIntoPlugin,
  isPluginEmbed,
  pluginSupportsSignedOutImport,
  requestPluginCapabilities,
  subscribeToPluginCapabilities,
  type PresetImportFailure,
} from '../utils/pluginBridge';

// Presets put into OrcaSlicer during this visit, shared by the catalog and the
// material page so a button stays checked after moving between them.
const importedThisVisit = new Set<number>();

const FAILURE_KEYS: Record<PresetImportFailure, string> = {
  not_found: 'presetImport.notPublished',
  offline: 'presetImport.offline',
  failed: 'presetImport.failed',
  unavailable: 'presetImport.failed',
};

/**
 * Signed out inside the OrcaSlicer tab, Import to OrcaSlicer asks the plugin to
 * put the preset straight into OrcaSlicer. `enabled` stays false on the site,
 * for a signed-in person and for a plugin too old to do it; callers then keep
 * their usual library flow.
 */
export function useSignedOutPresetImport(signedIn: boolean, onSignIn: () => void) {
  const { t } = useTranslation();
  const [supported, setSupported] = useState(() => pluginSupportsSignedOutImport());
  const [importedIds, setImportedIds] = useState<ReadonlySet<number>>(() => new Set(importedThisVisit));
  const [busyPresetId, setBusyPresetId] = useState<number | null>(null);

  useEffect(() => {
    if (signedIn || !isPluginEmbed()) return undefined;
    const unsubscribe = subscribeToPluginCapabilities(() => setSupported(pluginSupportsSignedOutImport()));
    requestPluginCapabilities();
    return unsubscribe;
  }, [signedIn]);

  const importPreset = useCallback(async (presetId: number, presetName = '') => {
    if (busyPresetId !== null) return;
    setBusyPresetId(presetId);
    try {
      const result = await importPresetIntoPlugin(presetId, presetName);
      if (!result.ok) {
        toast.error(t(FAILURE_KEYS[result.code]));
        return;
      }
      importedThisVisit.add(presetId);
      setImportedIds(new Set(importedThisVisit));
      const done = result.restartRequired
        ? t('presetImport.doneRestart', { name: result.name })
        : t('presetImport.done', { name: result.name });
      toast.success(`${done}\n${t('presetImport.signInHint')}`, 8000, undefined, {
        label: t('presetImport.signIn'),
        onClick: onSignIn,
      });
    } finally {
      setBusyPresetId(null);
    }
  }, [busyPresetId, onSignIn, t]);

  return {
    enabled: !signedIn && supported,
    importedIds,
    busyPresetId,
    importPreset,
  };
}
