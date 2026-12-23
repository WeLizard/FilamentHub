import { MutationObserver, QueryClient } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { toast } from '../components/Toast';
import { createMutationCache } from '../utils/mutationFailures';

const refusal = (status: number, code: string) =>
  Object.assign(new Error('refused'), { response: { status, data: { detail: { code } } } });

describe('actions without a failure handler', () => {
  const shown = vi.spyOn(toast, 'error');
  const run = (error: Error, options = {}) => {
    const client = new QueryClient({ mutationCache: createMutationCache() });
    const observer = new MutationObserver(client, { mutationFn: () => Promise.reject(error), ...options });
    return observer.mutate().catch(() => undefined);
  };

  beforeEach(() => shown.mockClear());

  it('say why they failed', async () => {
    await run(refusal(403, 'ERR_ACCESS_DENIED'));
    expect(shown).toHaveBeenCalledTimes(1);
  });

  it('stay quiet when the screen or the sign-in dialog answers', async () => {
    await run(refusal(409, 'ERR_ACCESS_DENIED'), { onError: () => undefined });
    await run(refusal(409, 'ERR_ACCESS_DENIED'), { meta: { failureHandled: true } });
    await run(refusal(401, 'ERR_NOT_AUTHENTICATED'));
    expect(shown).not.toHaveBeenCalled();
  });
});
