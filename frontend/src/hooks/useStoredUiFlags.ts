import { useCallback, useState } from 'react';

import {
  readUiPreference,
  uiScopeForUser,
  writeUiPreference,
} from '../utils/uiPreferences';

const read = <T extends string>(
  scope: string,
  preferenceKey: string,
  allowed: readonly T[],
  defaults: readonly T[],
): T[] => {
  const stored = readUiPreference(scope, preferenceKey);
  // An empty string is a real choice: everything switched off.
  if (stored == null) return [...defaults];
  const chosen = new Set(stored.split(','));
  return allowed.filter((value) => chosen.has(value));
};

/**
 * Remembers which of several independent switches are on, per account.
 * Values outside the allowlist are dropped, so a removed option cannot linger.
 */
export function useStoredUiFlags<T extends string>(
  preferenceKey: string,
  userId: number | null | undefined,
  allowed: readonly T[],
  defaults: readonly T[],
): [ReadonlySet<T>, (value: T) => void] {
  const scope = uiScopeForUser(userId);
  const [state, setState] = useState(() => ({
    preferenceKey,
    scope,
    values: read(scope, preferenceKey, allowed, defaults),
  }));
  // Another account or screen must not inherit the previous one's switches.
  const values = state.scope === scope && state.preferenceKey === preferenceKey
    ? state.values
    : read(scope, preferenceKey, allowed, defaults);

  const toggle = useCallback((value: T) => {
    if (!allowed.includes(value)) return;
    const current = read(scope, preferenceKey, allowed, defaults);
    const next = current.includes(value)
      ? current.filter((item) => item !== value)
      : allowed.filter((item) => item === value || current.includes(item));
    writeUiPreference(scope, preferenceKey, next.join(','));
    setState({ preferenceKey, scope, values: next });
  }, [allowed, defaults, preferenceKey, scope]);

  return [new Set(values), toggle];
}
