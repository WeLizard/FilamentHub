import { useEffect, useState } from 'react';
import { isPluginEmbed, requestPluginCapabilities, subscribeToPluginCapabilities } from '../utils/pluginBridge';

/** null while the embedded host is answering, false outside the host or after its timeout. */
export function usePluginCapability(capability: string): boolean | null {
  const embedded = isPluginEmbed();
  const [capabilities, setCapabilities] = useState<ReadonlySet<string> | null>(null);

  useEffect(() => {
    if (!embedded) return;
    const unsubscribe = subscribeToPluginCapabilities(setCapabilities);
    requestPluginCapabilities();
    const timeout = window.setTimeout(() => setCapabilities((known) => known ?? new Set<string>()), 1500);
    return () => {
      window.clearTimeout(timeout);
      unsubscribe();
    };
  }, [embedded]);

  return embedded ? capabilities?.has(capability) ?? null : false;
}
