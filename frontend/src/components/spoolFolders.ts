import { useState } from 'react';
import type { TFunction } from 'i18next';
import type { SpoolCollection, SpoolFeedParams } from '../api/client';
import { translateApiError } from '../utils/translateApiError';
import { readUiPreference, uiScopeForUser, writeUiPreference } from '../utils/uiPreferences';
import { toast } from './Toast';

export type SpoolFolderFilter = 'all' | 'none' | number;

export function showSpoolFolderError(t: TFunction, error: unknown) {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  toast.error(translateApiError(t, detail), undefined, 'spool-folders');
}

export function spoolFolderParams(filter: SpoolFolderFilter): Pick<SpoolFeedParams, 'collection_id' | 'no_collection'> {
  if (filter === 'none') return { no_collection: true };
  if (typeof filter === 'number') return { collection_id: filter };
  return {};
}

/**
 * Remembers the selected folder per user. A folder that no longer exists
 * falls back to "all" once the folder list is known.
 */
export function useSpoolFolderFilter(
  preferenceKey: string,
  userId: number | null | undefined,
  collections: SpoolCollection[] | undefined,
): [SpoolFolderFilter, (filter: SpoolFolderFilter) => void] {
  const scope = uiScopeForUser(userId);
  const [stored, setStored] = useState<{ scope: string; value: string | null }>(() => ({
    scope,
    value: readUiPreference(scope, preferenceKey),
  }));
  const raw = stored.scope === scope ? stored.value : readUiPreference(scope, preferenceKey);

  let filter: SpoolFolderFilter = 'all';
  if (raw === 'none') {
    filter = 'none';
  } else if (raw && /^\d+$/.test(raw)) {
    const id = Number(raw);
    if (!collections || collections.some((item) => item.id === id)) filter = id;
  }

  const setFilter = (next: SpoolFolderFilter) => {
    const value = String(next);
    writeUiPreference(scope, preferenceKey, value);
    setStored({ scope, value });
  };

  return [filter, setFilter];
}
