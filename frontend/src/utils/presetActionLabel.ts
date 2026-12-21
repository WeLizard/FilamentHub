import type { TFunction } from 'i18next';

import { isPluginEmbed } from './pluginBridge';

/** The catalog's add/import button label, shared by the card and the table row. */
export function presetActionLabel(
  t: TFunction,
  state: { saved: boolean; busy?: boolean; importedToOrca?: boolean },
): string {
  if (state.busy) return t('presetImport.importing');
  if (state.saved) return state.importedToOrca ? t('presetImport.inOrca') : t('catalogPage.addedToProfile');
  return isPluginEmbed() ? t('catalogPage.importToOrca') : t('catalogPage.addToProfile');
}
