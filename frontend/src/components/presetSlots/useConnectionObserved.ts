import { useEffect, useEffectEvent } from 'react';

/**
 * Tell the screen around a connection that the printer has been read: once for
 * each reading, however often that screen draws itself anew. The screen answers
 * by reading the printer again, so repeating the call on every render would
 * never stop.
 */
export function useConnectionObserved(
  lastObservationAt: string | null | undefined,
  onConnectionObserved: (() => void) | undefined,
) {
  const tell = useEffectEvent(() => onConnectionObserved?.());
  useEffect(() => {
    if (lastObservationAt) tell();
  }, [lastObservationAt]);
}
