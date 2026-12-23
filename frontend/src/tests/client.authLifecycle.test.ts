import { beforeEach, describe, expect, it, vi } from 'vitest';
import { AxiosError, CanceledError, type AxiosInstance, type InternalAxiosRequestConfig } from 'axios';
import { QueryClient, QueryObserver } from '@tanstack/react-query';

const state = vi.hoisted(() => ({
  api: null as AxiosInstance | null,
  adapter: vi.fn(), post: vi.fn(), reportPlugin: vi.fn(),
  access: 'access-a' as string | null, refresh: 'refresh-a' as string | null,
  cookie: false, csrf: null as string | null, plugin: false,
  remove: vi.fn(),
  logoutPending: false,
}));

vi.mock('axios', async (importOriginal) => {
  const actual = await importOriginal<typeof import('axios')>();
  return { ...actual, default: {
    ...actual.default,
    create: (config: Parameters<typeof actual.default.create>[0]) => {
      const api = actual.default.create(config);
      api.defaults.adapter = (request) => state.adapter(request);
      state.api = api;
      return api;
    },
    post: state.post,
  } };
});
vi.mock('../utils/auth', () => ({
  getToken: () => state.access, getRefreshToken: () => state.refresh,
  getCsrfToken: () => state.csrf, isCookieAuthMode: () => state.cookie,
  isJwtAuthMode: () => !state.cookie, isOrcaEmbedded: () => false,
  shouldPersistTokensLocally: () => !state.cookie,
  setToken: (token: string) => { state.access = token; },
  setRefreshToken: (token: string) => { state.refresh = token; },
  removeToken: () => { state.remove(); state.access = null; state.refresh = null; },
  markLogoutPending: () => { state.logoutPending = true; },
  isLogoutPending: () => state.logoutPending,
  clearLogoutPending: () => { state.logoutPending = false; },
}));
vi.mock('../utils/pluginBridge', () => ({
  isPluginEmbed: () => state.plugin, reportPluginSessionToPlugin: state.reportPlugin,
}));

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((done, fail) => { resolve = done; reject = fail; });
  return { promise, resolve, reject };
}
function failure(config: InternalAxiosRequestConfig, status = 401, code = 'ERR_INVALID_TOKEN') {
  return new AxiosError('Request rejected', 'ERR_BAD_REQUEST', config, undefined, {
    config, status, statusText: 'Rejected', headers: {}, data: { detail: { code } },
  });
}
const refreshed = { data: { access_token: 'access-new', refresh_token: 'refresh-new' } };
const until = async (condition: () => boolean) => { await vi.waitFor(() => expect(condition()).toBe(true)); };
async function load() { vi.resetModules(); return import('../api/client'); }

describe('account request lifecycle', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    state.adapter.mockReset(); state.post.mockReset();
    state.access = 'access-a'; state.refresh = 'refresh-a';
    state.cookie = false; state.csrf = null; state.plugin = false;
    state.logoutPending = false;
  });

  it.each(['get', 'head'])('aborts an unsignalled %s transport at the identity boundary', async (method) => {
    const { beginAuthSessionTransition } = await load();
    state.adapter.mockImplementation((config) => new Promise((_, reject) => {
      config.signal?.addEventListener('abort', () => reject(new CanceledError(undefined, config)), { once: true });
    }));
    const result = state.api!.request({ method, url: '/private-read' }).catch((error) => error);
    await until(() => state.adapter.mock.calls.length === 1);
    const config = state.adapter.mock.calls[0][0];
    expect(config.signal).toBeInstanceOf(AbortSignal);
    beginAuthSessionTransition();
    expect(config.signal.aborted).toBe(true);
    expect(await result).toMatchObject({ code: 'ERR_CANCELED' });
    expect(state.post).not.toHaveBeenCalled();
    state.adapter.mockImplementation(async (current) => ({ data: 'new-account', config: current, status: 200, headers: {} }));
    await expect(state.api!.get('/private-read')).resolves.toMatchObject({ data: 'new-account' });
  });

  it('keeps the retried HTTP transport cancellable until its response settles', async () => {
    const { beginAuthSessionTransition } = await load();
    state.post.mockResolvedValue(refreshed);
    state.adapter.mockImplementation((config) => {
      if (!config._retry) return Promise.reject(failure(config));
      return new Promise((_, reject) => {
        config.signal?.addEventListener('abort', () => reject(new CanceledError(undefined, config)), { once: true });
      });
    });
    const caller = new AbortController();
    const add = vi.spyOn(caller.signal, 'addEventListener');
    const remove = vi.spyOn(caller.signal, 'removeEventListener');
    const result = state.api!.get('/private-read', { signal: caller.signal }).catch((error) => error);
    await until(() => state.adapter.mock.calls.length === 2);
    const retryConfig = state.adapter.mock.calls[1][0];
    expect(retryConfig.signal.aborted).toBe(false);
    expect(remove).not.toHaveBeenCalled();
    beginAuthSessionTransition();
    expect(retryConfig.signal.aborted).toBe(true);
    expect(await result).toMatchObject({ code: 'ERR_CANCELED' });
    expect(add).toHaveBeenCalledOnce();
    expect(remove).toHaveBeenCalledOnce();
    expect(state.post).toHaveBeenCalledOnce();
  });

  it.each(['success', 'failure', 'cancel'])('releases caller listeners and settled transports after %s', async (outcome) => {
    const { beginAuthSessionTransition } = await load();
    const caller = new AbortController();
    const add = vi.spyOn(caller.signal, 'addEventListener');
    const remove = vi.spyOn(caller.signal, 'removeEventListener');
    const response = deferred<unknown>();
    state.adapter.mockImplementation((config) => {
      config.signal?.addEventListener('abort', () => response.reject(new CanceledError(undefined, config)), { once: true });
      return response.promise;
    });
    const result = state.api!.get('/private-read', { signal: caller.signal }).catch((error) => error);
    await until(() => state.adapter.mock.calls.length === 1);
    const config = state.adapter.mock.calls[0][0];
    if (outcome === 'success') response.resolve({ data: {}, config, status: 200, headers: {} });
    else if (outcome === 'failure') response.reject(failure(config, 500));
    else caller.abort();
    await result;
    expect(add).toHaveBeenCalledOnce();
    expect(remove).toHaveBeenCalledOnce();
    beginAuthSessionTransition();
    expect(config.signal.aborted).toBe(outcome === 'cancel');
  });

  it.each([
    ['post', '/auth/login'], ['post', '/auth/register'],
    ['patch', '/private-mutation'], ['get', '/auth/oauth/google/url'],
  ])('waits for the actual %s %s response across an identity boundary', async (method, url) => {
    const { beginAuthSessionTransition } = await load();
    const response = deferred<unknown>();
    state.adapter.mockReturnValue(response.promise);
    const settled = vi.fn();
    const result = state.api!.request({ method, url }).catch((error) => error).then(settled);
    await until(() => state.adapter.mock.calls.length === 1);
    const config = state.adapter.mock.calls[0][0];
    beginAuthSessionTransition();
    await Promise.resolve();
    expect(config.signal).toBeUndefined();
    expect(settled).not.toHaveBeenCalled();
    response.resolve({ data: {}, config, status: 200, headers: {} });
    await result;
    expect(settled).toHaveBeenCalledOnce();
  });

  it('allows an active public observer to refetch after its old transport is cancelled', async () => {
    const { beginAuthSessionTransition } = await load();
    state.adapter.mockImplementationOnce((config) => new Promise((_, reject) => {
      config.signal?.addEventListener('abort', () => reject(new CanceledError(undefined, config)), { once: true });
    })).mockImplementation(async (config) => ({ data: 'fresh-catalog', config, status: 200, headers: {} }));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const observer = new QueryObserver(client, {
      queryKey: ['public-catalog'], queryFn: async () => (await state.api!.get('/public-catalog')).data,
    });
    const unsubscribe = observer.subscribe(() => {});
    try {
      await until(() => state.adapter.mock.calls.length === 1);
      beginAuthSessionTransition();
      await client.cancelQueries();
      await client.refetchQueries({ type: 'active' });
      expect(observer.getCurrentResult().data).toBe('fresh-catalog');
      expect(state.adapter.mock.calls[0][0].signal.aborted).toBe(true);
      expect(state.adapter.mock.calls[1][0].signal.aborted).toBe(false);
    } finally { unsubscribe(); client.clear(); }
  });

  it.each(['refresh', 'logout'] as const)('keeps raw %s under the session lock until the HTTP response arrives', async (operation) => {
    const { authAPI, beginAuthSessionTransition, withAuthSessionLock } = await load();
    const response = deferred<typeof refreshed>();
    state.post.mockReturnValue(response.promise);
    const request = authAPI[operation]();
    const nextOperation = vi.fn();
    const next = withAuthSessionLock(async () => { nextOperation(); });
    await until(() => state.post.mock.calls.length === 1);
    beginAuthSessionTransition();
    await Promise.resolve();
    expect(state.post.mock.calls[0][2].signal).toBeUndefined();
    expect(nextOperation).not.toHaveBeenCalled();
    response.resolve(refreshed);
    await Promise.all([request, next]);
    expect(nextOperation).toHaveBeenCalledOnce();
  });

  it.each([
    ['spools', 'logout'], ['spools', 'unmount'],
    ['printers', 'logout'], ['printers', 'unmount'],
  ])('aborts the %s HTTP transport on %s', async (resource, boundary) => {
    const { spoolsAPI, physicalPrintersAPI } = await load();
    const aborted = vi.fn();
    state.adapter.mockImplementation((config) => new Promise((_, reject) => {
      config.signal?.addEventListener('abort', () => {
        aborted();
        reject(new CanceledError(undefined, config));
      }, { once: true });
    }));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const observer = new QueryObserver<unknown>(client, {
      queryKey: [resource],
      queryFn: ({ signal }) => resource === 'spools'
        ? spoolsAPI.list(signal) : physicalPrintersAPI.list(signal),
    });
    const unsubscribe = observer.subscribe(() => {});
    try {
      await until(() => state.adapter.mock.calls.length === 1);
      const request = state.adapter.mock.calls[0][0];
      expect(request.signal).toBeInstanceOf(AbortSignal);
      if (boundary === 'logout') await client.cancelQueries();
      else unsubscribe();
      expect(request.signal.aborted).toBe(true);
      expect(aborted).toHaveBeenCalledOnce();
      expect(state.post).not.toHaveBeenCalled();
      expect(state.remove).not.toHaveBeenCalled();
    } finally {
      unsubscribe();
      client.clear();
    }
  });

  it.each([
    'preferences',
    'accessible-brands',
    'deletion-stats',
    'preset-stats',
    'notifications',
    'saved-presets',
  ])('aborts the %s account read transport when queries are cancelled', async (resource) => {
    const { authAPI, notificationsAPI, savedPresetsAPI } = await load();
    const aborted = vi.fn();
    state.adapter.mockImplementation((config) => new Promise((_, reject) => {
      config.signal?.addEventListener('abort', () => {
        aborted();
        reject(new CanceledError(undefined, config));
      }, { once: true });
    }));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const observer = new QueryObserver<unknown>(client, {
      queryKey: ['account-read', resource],
      queryFn: ({ signal }) => {
        if (resource === 'preferences') return authAPI.getPreferences(signal);
        if (resource === 'accessible-brands') return authAPI.getAccessibleBrands(signal);
        if (resource === 'deletion-stats') return authAPI.getDeletionStats(signal);
        if (resource === 'preset-stats') return authAPI.getPresetsStats(signal);
        if (resource === 'notifications') {
          return notificationsAPI.listFeed({ limit: 50 }, signal);
        }
        return savedPresetsAPI.list(signal);
      },
    });
    const unsubscribe = observer.subscribe(() => {});
    try {
      await until(() => state.adapter.mock.calls.length === 1);
      const request = state.adapter.mock.calls[0][0];
      expect(request.signal).toBeInstanceOf(AbortSignal);
      await client.cancelQueries();
      expect(request.signal.aborted).toBe(true);
      expect(aborted).toHaveBeenCalledOnce();
      expect(state.post).not.toHaveBeenCalled();
      expect(state.remove).not.toHaveBeenCalled();
    } finally {
      unsubscribe();
      client.clear();
    }
  });

  it.each([
    ['printer-profile-list', (apis: Awaited<ReturnType<typeof load>>, signal: AbortSignal) => (
      apis.printerProfilesAPI.list({ page: 1, size: 50 }, signal)
    )],
    ['printer-profile', (apis: Awaited<ReturnType<typeof load>>, signal: AbortSignal) => (
      apis.printerProfilesAPI.get(7, signal)
    )],
    ['print-profile-list', (apis: Awaited<ReturnType<typeof load>>, signal: AbortSignal) => (
      apis.printProfilesAPI.list({ page: 1, size: 50 }, signal)
    )],
    ['printer-bindings', (apis: Awaited<ReturnType<typeof load>>, signal: AbortSignal) => (
      apis.physicalPrintersAPI.listBindings(signal)
    )],
    ['settings-printer-bindings', (apis: Awaited<ReturnType<typeof load>>, signal: AbortSignal) => (
      apis.physicalPrintersAPI.listBindingsForSettings(signal)
    )],
    ['current-printer-context', (apis: Awaited<ReturnType<typeof load>>, signal: AbortSignal) => (
      apis.physicalPrintersAPI.getCurrent(signal)
    )],
  ])('aborts the %s read transport when queries are cancelled', async (_resource, request) => {
    const apis = await load();
    const aborted = vi.fn();
    state.adapter.mockImplementation((config) => new Promise((_, reject) => {
      config.signal?.addEventListener('abort', () => {
        aborted();
        reject(new CanceledError(undefined, config));
      }, { once: true });
    }));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const observer = new QueryObserver<unknown>(client, {
      queryKey: ['profile-binding-read', _resource],
      queryFn: ({ signal }) => request(apis, signal),
    });
    const unsubscribe = observer.subscribe(() => {});
    try {
      await until(() => state.adapter.mock.calls.length === 1);
      const transport = state.adapter.mock.calls[0][0];
      expect(transport.signal).toBeInstanceOf(AbortSignal);
      await client.cancelQueries();
      expect(transport.signal.aborted).toBe(true);
      expect(aborted).toHaveBeenCalledOnce();
    } finally {
      unsubscribe();
      client.clear();
    }
  });

  it('stops a paginated profile read when cancellation reaches the second page', async () => {
    const { printerProfilesAPI } = await load();
    const secondPageAborted = vi.fn();
    state.adapter.mockImplementation((config) => {
      const page = Number(config.params?.page);
      if (page === 1) {
        return Promise.resolve({
          data: { items: [], total: 0, page: 1, size: 100, pages: 3 },
          status: 200,
          statusText: 'OK',
          headers: {},
          config,
        });
      }
      return new Promise((_, reject) => {
        config.signal?.addEventListener('abort', () => {
          secondPageAborted();
          reject(new CanceledError(undefined, config));
        }, { once: true });
      });
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const observer = new QueryObserver<unknown>(client, {
      queryKey: ['printer-profiles', 'all-owned', 11],
      queryFn: ({ signal }) => printerProfilesAPI.listAllOwned(11, signal),
    });
    const unsubscribe = observer.subscribe(() => {});
    try {
      await until(() => state.adapter.mock.calls.length === 2);
      const [firstRequest] = state.adapter.mock.calls[0];
      const [secondRequest] = state.adapter.mock.calls[1];
      expect(firstRequest.signal).toBeInstanceOf(AbortSignal);
      expect(secondRequest.signal).toBeInstanceOf(AbortSignal);
      expect(secondRequest.params.page).toBe(2);
      await client.cancelQueries();
      expect(secondRequest.signal.aborted).toBe(true);
      expect(secondPageAborted).toHaveBeenCalledOnce();
      await Promise.resolve();
      expect(state.adapter).toHaveBeenCalledTimes(2);
    } finally {
      unsubscribe();
      client.clear();
    }
  });

  it('returns wrong-password business rejection without refresh or repeated mutation', async () => {
    await load();
    state.adapter.mockImplementation(async (config) => { throw failure(config, 401, 'ERR_WRONG_PASSWORD'); });
    await expect(state.api!.patch('/auth/me/password', { current_password: 'wrong' })).rejects.toMatchObject({ response: { status: 401 } });
    await expect(state.api!.delete('/auth/me', { data: { password_confirm: 'wrong' } })).rejects.toMatchObject({ response: { status: 401 } });
    expect(state.adapter).toHaveBeenCalledTimes(2);
    expect(state.post).not.toHaveBeenCalled();
    expect(state.remove).not.toHaveBeenCalled();
  });

  it('keeps the session on a printer-bridge connector rejection', async () => {
    await load();
    state.adapter.mockImplementation(async (config) => { throw failure(config, 401, 'ERR_PRINTER_BRIDGE_UNAUTHORIZED'); });
    await expect(state.api!.post('/printer-bridge/connectors/7/recovery-code')).rejects.toMatchObject({ response: { status: 401 } });
    expect(state.adapter).toHaveBeenCalledOnce();
    expect(state.post).not.toHaveBeenCalled();
    expect(state.remove).not.toHaveBeenCalled();
  });

  it('propagates a definitive scheduled refresh rejection as an expiry event', async () => {
    const { authAPI } = await load();
    const expired = vi.fn();
    window.addEventListener('authSessionExpired', expired);
    try {
      state.post.mockRejectedValue({ response: { status: 401 } });
      await expect(authAPI.refresh()).rejects.toMatchObject({ response: { status: 401 } });
      expect(expired).toHaveBeenCalledOnce();
      expect(state.remove).toHaveBeenCalledOnce();
    } finally { window.removeEventListener('authSessionExpired', expired); }
  });

  it.each([403, 500])('does not expire a scheduled refresh on status %s', async (status) => {
    const { authAPI } = await load();
    const expired = vi.fn();
    window.addEventListener('authSessionExpired', expired);
    try {
      state.post.mockRejectedValue({ response: { status } });
      await expect(authAPI.refresh()).rejects.toMatchObject({ response: { status } });
      expect(expired).not.toHaveBeenCalled();
      expect(state.remove).not.toHaveBeenCalled();
    } finally { window.removeEventListener('authSessionExpired', expired); }
  });

  it('does not expire a replacement account on an old scheduled refresh rejection', async () => {
    const { authAPI, beginAuthSessionTransition } = await load();
    const expired = vi.fn();
    window.addEventListener('authSessionExpired', expired);
    try {
      const response = deferred<never>();
      state.post.mockReturnValue(response.promise);
      const request = authAPI.refresh().catch((error) => error);
      await until(() => state.post.mock.calls.length === 1);
      beginAuthSessionTransition();
      state.access = 'access-b'; state.refresh = 'refresh-b';
      response.reject({ response: { status: 401 } });
      await request;
      expect(expired).not.toHaveBeenCalled();
      expect(state.access).toBe('access-b');
    } finally { window.removeEventListener('authSessionExpired', expired); }
  });

  it('gives a replacement account its own refresh instead of inheriting an older rejection', async () => {
    const { beginAuthSessionTransition } = await load();
    const oldRefresh = deferred<never>();
    state.post.mockReturnValueOnce(oldRefresh.promise).mockResolvedValueOnce({
      data: { access_token: 'access-b-new', refresh_token: 'refresh-b-new' },
    });
    state.adapter.mockImplementation(async (config) => {
      if (config.url === '/private-b' && config._retry) {
        return { data: { owner: 'b' }, status: 200, headers: {}, config };
      }
      throw failure(config);
    });
    const oldRequest = state.api!.get('/auth/me').catch((error) => error);
    await until(() => state.post.mock.calls.length === 1);
    beginAuthSessionTransition();
    state.access = 'access-b'; state.refresh = 'refresh-b';
    const newRequest = state.api!.get('/private-b').catch((error) => error);
    await until(() => state.adapter.mock.calls.length === 2);
    oldRefresh.reject({ response: { status: 401 } });
    await oldRequest;
    expect(await newRequest).toMatchObject({ data: { owner: 'b' } });
    expect(state.post).toHaveBeenCalledTimes(2);
    expect(state.access).toBe('access-b-new');
    expect(state.remove).not.toHaveBeenCalled();
  });

  it('bounds every concurrent unauthorized request to one retry', async () => {
    await load();
    const refresh = deferred<typeof refreshed>();
    state.post.mockReturnValue(refresh.promise);
    state.adapter.mockImplementation(async (config) => { throw failure(config); });
    const requests = Promise.allSettled([state.api!.get('/auth/me'), state.api!.get('/private-b')]);
    await until(() => state.adapter.mock.calls.length === 2 && state.post.mock.calls.length === 1);
    refresh.resolve(refreshed);
    const results = await requests;
    expect(results.every((result) => result.status === 'rejected')).toBe(true);
    expect(state.post).toHaveBeenCalledOnce();
    expect(state.adapter.mock.calls.map(([config]) => config.url).sort()).toEqual(['/auth/me', '/auth/me', '/private-b', '/private-b']);
  });

  it('never replays an old-account mutation when its 401 arrives after a new login', async () => {
    const { beginAuthSessionTransition } = await load();
    const oldResponse = deferred<never>();
    state.adapter.mockReturnValue(oldResponse.promise);
    const result = state.api!.patch('/private-mutation', { value: 'a' }).catch((error) => error);
    await until(() => state.adapter.mock.calls.length === 1);
    const oldConfig = state.adapter.mock.calls[0][0];
    beginAuthSessionTransition();
    state.access = 'access-b'; state.refresh = 'refresh-b';
    oldResponse.reject(failure(oldConfig));
    expect(await result).toMatchObject({ name: 'StaleRefreshResponseError' });
    expect(state.adapter).toHaveBeenCalledOnce();
    expect(state.post).not.toHaveBeenCalled();
    expect(state.access).toBe('access-b');
    expect(state.remove).not.toHaveBeenCalled();
  });

  it('does not clear a new account on a stale refresh failure', async () => {
    const { beginAuthSessionTransition } = await load();
    const refresh = deferred<never>();
    state.post.mockReturnValue(refresh.promise);
    state.adapter.mockImplementation(async (config) => { throw failure(config); });
    const result = state.api!.get('/auth/me').catch((error) => error);
    await until(() => state.post.mock.calls.length === 1);
    beginAuthSessionTransition();
    state.access = 'access-b'; state.refresh = 'refresh-b';
    refresh.reject({ response: { status: 401 } });
    expect(await result).toMatchObject({ name: 'StaleRefreshResponseError' });
    expect(state.access).toBe('access-b');
    expect(state.remove).not.toHaveBeenCalled();
  });

  it('rejects a late success before an old mutation can run cache-updating callbacks', async () => {
    const { beginAuthSessionTransition } = await load();
    const response = deferred<unknown>();
    state.adapter.mockReturnValue(response.promise);
    const onSuccess = vi.fn();
    const request = state.api!.patch('/private-mutation', {}).then(onSuccess).catch((error) => error);
    await until(() => state.adapter.mock.calls.length === 1);
    beginAuthSessionTransition();
    response.resolve({ data: { owner: 'account-a' }, config: state.adapter.mock.calls[0][0], status: 200, headers: {} });
    expect(await request).toMatchObject({ name: 'StaleRefreshResponseError' });
    expect(onSuccess).not.toHaveBeenCalled();
  });

  it('cancels a queued request without replay or timeout misclassification', async () => {
    await load();
    const refresh = deferred<typeof refreshed>();
    state.post.mockReturnValue(refresh.promise);
    state.adapter.mockImplementation(async (config) => {
      if (!config._retry) throw failure(config);
      return { data: {}, status: 200, headers: {}, config };
    });
    const first = state.api!.get('/auth/me');
    await until(() => state.post.mock.calls.length === 1);
    const controller = new AbortController();
    const second = state.api!.get('/private-b', { signal: controller.signal }).catch((error) => error);
    await until(() => state.adapter.mock.calls.length === 2);
    controller.abort();
    const canceled = await second;
    expect(canceled.code).toBe('ERR_CANCELED');
    expect(canceled.response).toBeUndefined();
    refresh.resolve(refreshed);
    await first;
    expect(state.adapter.mock.calls.filter(([config]) => config.url === '/private-b')).toHaveLength(1);
    state.adapter.mockRejectedValue(new CanceledError());
    await expect(state.api!.get('/public')).rejects.toMatchObject({ code: 'ERR_CANCELED' });
  });

  it.each([500, 503, 0])('preserves credentials when refresh fails with transport status %s', async (status) => {
    await load();
    state.adapter.mockImplementation(async (config) => { throw failure(config); });
    const error = status ? { response: { status } } : new Error('offline');
    state.post.mockRejectedValue(error);
    await expect(state.api!.get('/auth/me')).rejects.toBe(error);
    expect(state.access).toBe('access-a');
    expect(state.remove).not.toHaveBeenCalled();
  });

  it('does not notify the plugin or replay after a delayed capability crosses logout', async () => {
    const { beginAuthSessionTransition } = await load();
    state.plugin = true;
    const capability = deferred<{ data: { plugin_token: string } }>();
    state.post.mockResolvedValueOnce(refreshed).mockReturnValueOnce(capability.promise);
    state.adapter.mockImplementation(async (config) => { throw failure(config); });
    const result = state.api!.get('/auth/me').catch((error) => error);
    await until(() => state.post.mock.calls.length === 2);
    beginAuthSessionTransition();
    capability.resolve({ data: { plugin_token: 'obsolete' } });
    expect(await result).toMatchObject({ name: 'StaleRefreshResponseError' });
    expect(state.reportPlugin).not.toHaveBeenCalled();
    expect(state.adapter).toHaveBeenCalledOnce();
  });

  it('marks the sign-out as unfinished until the server has closed the session', async () => {
    const { authAPI } = await load();
    const response = deferred<{ data: null }>();
    state.post.mockReturnValue(response.promise);
    const logout = authAPI.logout();
    // Set before anything asynchronous: a page that goes away now leaves the mark behind.
    expect(state.logoutPending).toBe(true);
    await until(() => state.post.mock.calls.length === 1);
    // The request must outlive a reload or a closed tab.
    expect(state.post.mock.calls[0][2]).toMatchObject({ adapter: 'fetch', fetchOptions: { keepalive: true } });
    expect(state.logoutPending).toBe(true);
    response.resolve({ data: null });
    await logout;
    expect(state.logoutPending).toBe(false);
  });

  it('keeps the sign-out unfinished when the server could not be asked', async () => {
    const { authAPI } = await load();
    state.post.mockRejectedValue(new Error('offline'));
    await expect(authAPI.logout()).rejects.toThrow('offline');
    expect(state.logoutPending).toBe(true);
    expect(state.remove).toHaveBeenCalledOnce();
  });

  it('renews a run-out access token quietly so the server can still close the session', async () => {
    const { authAPI, AUTH_SESSION_EXPIRED_EVENT } = await load();
    const expired = vi.fn();
    window.addEventListener(AUTH_SESSION_EXPIRED_EVENT, expired);
    try {
      state.post
        .mockRejectedValueOnce({ response: { status: 401 } })
        .mockResolvedValueOnce(refreshed)
        .mockResolvedValueOnce({ data: null });
      await authAPI.logout();
      expect(state.post.mock.calls.map(([url]) => url)).toEqual([
        '/api/v1/auth/logout', '/api/v1/auth/refresh', '/api/v1/auth/logout',
      ]);
      // The second request closes the renewed session, not the one that ran out.
      expect(state.post.mock.calls[2][1]).toEqual({ refresh_token: 'refresh-new' });
      expect(state.post.mock.calls[2][2].headers.Authorization).toBe('Bearer access-new');
      expect(state.logoutPending).toBe(false);
      expect(expired).not.toHaveBeenCalled();
    } finally { window.removeEventListener(AUTH_SESSION_EXPIRED_EVENT, expired); }
  });

  it('treats a session the server no longer knows as closed, without announcing an expiry', async () => {
    const { authAPI, AUTH_SESSION_EXPIRED_EVENT } = await load();
    const expired = vi.fn();
    window.addEventListener(AUTH_SESSION_EXPIRED_EVENT, expired);
    try {
      state.post.mockRejectedValue({ response: { status: 401 } });
      await authAPI.logout();
      expect(state.post).toHaveBeenCalledTimes(2);
      expect(state.logoutPending).toBe(false);
      expect(expired).not.toHaveBeenCalled();
    } finally { window.removeEventListener(AUTH_SESSION_EXPIRED_EVENT, expired); }
  });

  it('finishes an unfinished sign-out on the next page and asks nothing when there is none', async () => {
    const { finishPendingLogout } = await load();
    state.post.mockResolvedValue({ data: null });
    await finishPendingLogout();
    expect(state.post).not.toHaveBeenCalled();
    state.logoutPending = true;
    await finishPendingLogout();
    expect(state.post.mock.calls.map(([url]) => url)).toEqual(['/api/v1/auth/logout']);
    expect(state.logoutPending).toBe(false);
    // Unreachable server: no error for the caller, the mark stays for the next load.
    state.logoutPending = true;
    state.post.mockRejectedValue(new Error('offline'));
    await expect(finishPendingLogout()).resolves.toBeUndefined();
    expect(state.logoutPending).toBe(true);
  });

  it('serializes external token restoration and login behind pending logout', async () => {
    const { authAPI, withAuthSessionLock } = await load();
    const response = deferred<{ data: null }>();
    state.post.mockReturnValue(response.promise);
    state.adapter.mockImplementation(async (config) => ({ data: refreshed.data, config, status: 200, headers: {} }));
    const logout = authAPI.logout();
    const restore = withAuthSessionLock(async () => { state.access = 'restored'; state.refresh = 'restored-refresh'; });
    const login = authAPI.login({ email: 'next@example.com', password: 'password' });
    await until(() => state.post.mock.calls.length === 1);
    expect(state.access).toBe('access-a');
    expect(state.adapter).not.toHaveBeenCalled();
    response.resolve({ data: null });
    await Promise.all([logout, restore, login]);
    expect(state.access).toBe('restored');
    expect(state.remove).toHaveBeenCalledOnce();
    expect(state.adapter).toHaveBeenCalledOnce();
  });

  it('does not refresh an anonymous cookie probe but accepts a readable CSRF candidate', async () => {
    state.cookie = true; state.access = null; state.refresh = null;
    await load();
    state.adapter.mockImplementation(async (config) => { throw failure(config); });
    await expect(state.api!.get('/auth/me')).rejects.toMatchObject({ response: { status: 401 } });
    expect(state.post).not.toHaveBeenCalled();
    state.csrf = 'candidate';
    state.post.mockResolvedValue(refreshed);
    await expect(state.api!.get('/auth/me')).rejects.toMatchObject({ response: { status: 401 } });
    expect(state.post).toHaveBeenCalledOnce();
  });
});
