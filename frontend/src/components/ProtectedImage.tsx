import { useEffect, useState } from 'react';
import { getProtectedImageBlob } from '../api/client';
import { useAuth } from '../contexts/AuthContext';

export function useProtectedImage(src: string) {
  const { user } = useAuth();
  const account = user?.id;
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState<{
    src: string; account: typeof account; attempt: number;
    status: 'loading' | 'ready' | 'error'; objectUrl: string | null;
  } | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    let objectUrl: string | null = null;
    const identity = { src, account, attempt };
    void getProtectedImageBlob(src, controller.signal).then((blob) => {
      if (controller.signal.aborted) return;
      objectUrl = URL.createObjectURL(blob);
      setState({ ...identity, status: 'loading', objectUrl });
    }).catch(() => {
      if (!controller.signal.aborted) setState({ ...identity, status: 'error', objectUrl: null });
    });
    return () => {
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [src, account, attempt]);

  const current = state?.src === src && state.account === account && state.attempt === attempt ? state : null;
  // The old URL is revoked by cleanup. Discard it even on a quick A → B → A switch.
  if (state && !current) setState(null);
  const finish = (status: 'ready' | 'error') => {
    setState((previous) => previous && previous === current ? { ...previous, status } : previous);
  };
  return {
    status: current?.status ?? 'loading',
    objectUrl: current?.status === 'error' ? null : current?.objectUrl ?? null,
    retry: () => setAttempt((value) => value + 1),
    onLoad: () => finish('ready'),
    onError: () => finish('error'),
  };
}
