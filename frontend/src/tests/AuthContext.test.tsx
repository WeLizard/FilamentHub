import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render as renderView, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query';
import { useLayoutEffect, type ReactNode } from 'react';

const authApiMocks = vi.hoisted(() => ({
  login: vi.fn(),
  me: vi.fn(),
  logout: vi.fn(),
  register: vi.fn(),
  createPluginSession: vi.fn(),
  getMaintenanceStatus: vi.fn(),
}));

const workstationKeyMocks = vi.hoisted(() => ({
  create: vi.fn(),
  revoke: vi.fn(),
}));

const authUtilsMocks = vi.hoisted(() => ({
  getRefreshToken: vi.fn(() => 'refresh-token'),
  getToken: vi.fn((): string | null => null),
  getCsrfToken: vi.fn((): string | null => null),
  hasSessionCandidate: vi.fn(() => false),
  isCookieAuthMode: vi.fn(() => false),
  isOrcaEmbedded: vi.fn(() => false),
  removeToken: vi.fn(),
  setRefreshToken: vi.fn(),
  setToken: vi.fn(),
  setUserId: vi.fn(),
  shouldPersistTokensLocally: vi.fn(() => true),
  isLogoutPending: vi.fn(() => false),
  clearLogoutPending: vi.fn(),
}));

const finishPendingLogout = vi.hoisted(() => vi.fn(async () => undefined));

vi.mock('../api/client', () => ({
  authAPI: authApiMocks,
  finishPendingLogout,
  AUTH_SESSION_EXPIRED_EVENT: 'authSessionExpired',
  beginAuthSessionTransition: vi.fn(),
  withAuthSessionLock: (operation: () => Promise<unknown>) => operation(),
  workstationKeyAPI: workstationKeyMocks,
}));

vi.mock('../utils/auth', () => authUtilsMocks);

const pluginBridgeMocks = vi.hoisted(() => ({
  isPluginEmbed: vi.fn(() => false),
  reportLogoutToPlugin: vi.fn(),
  reportPluginSessionToPlugin: vi.fn(),
  subscribeToPluginLogout: vi.fn(() => undefined),
  subscribeToPluginAuthRestore: vi.fn(() => undefined),
  subscribeToWorkstationKeyState: vi.fn((_listener: unknown) => undefined),
  reportWorkstationKeyToPlugin: vi.fn(),
}));

vi.mock('../utils/pluginBridge', () => pluginBridgeMocks);

import { AuthProvider } from '../contexts/AuthProvider';
import { useAuth } from '../contexts/AuthContext';

let queryClient: QueryClient;
let currentAuth: ReturnType<typeof useAuth>;
const render = (ui: ReactNode) => renderView(
  <QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>,
);

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((done, fail) => { resolve = done; reject = fail; });
  return { promise, resolve, reject };
}

function AuthProbe() {
  const auth = useAuth();
  useLayoutEffect(() => { currentAuth = auth; }, [auth]);

  return (
    <div>
      <div data-testid="is-loading">{String(auth.isLoading)}</div>
      <div data-testid="is-authenticated">{String(auth.isAuthenticated)}</div>
      <div data-testid="user-email">{auth.user?.email ?? 'none'}</div>
      <div data-testid="maintenance-mode">{String(auth.isMaintenanceMode)}</div>
      <div data-testid="maintenance-message">{auth.maintenanceMessage ?? 'none'}</div>
      <button onClick={() => auth.login('user@example.com', 'secret')} type="button">
        login
      </button>
      <button onClick={() => auth.logout()} type="button">
        logout
      </button>
      <button
        onClick={() =>
          auth.register({
            email: 'user@example.com',
            username: 'user',
            password: 'secret',
          } as Parameters<typeof auth.register>[0])
        }
        type="button"
      >
        register
      </button>
    </div>
  );
}

describe('AuthContext', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    authUtilsMocks.getToken.mockReturnValue(null);
    authUtilsMocks.isCookieAuthMode.mockReturnValue(false);
    authUtilsMocks.isOrcaEmbedded.mockReturnValue(false);
    authUtilsMocks.shouldPersistTokensLocally.mockReturnValue(true);
    authUtilsMocks.getCsrfToken.mockReturnValue(null);
    authUtilsMocks.isLogoutPending.mockReturnValue(false);
    finishPendingLogout.mockImplementation(async () => undefined);
    authUtilsMocks.hasSessionCandidate.mockImplementation(() => Boolean(authUtilsMocks.getToken())
      || (authUtilsMocks.isCookieAuthMode() && !authUtilsMocks.isOrcaEmbedded()
        && Boolean(authUtilsMocks.getCsrfToken())));
    pluginBridgeMocks.isPluginEmbed.mockReturnValue(false);

    authApiMocks.getMaintenanceStatus.mockResolvedValue({
      maintenance_mode: false,
      message: null,
    });
  });

  it('has unauthenticated initial state after bootstrap', async () => {
    render(
      <AuthProvider>
        <AuthProbe />
      </AuthProvider>
    );

    expect(screen.getByTestId('is-loading')).toHaveTextContent('true');

    await waitFor(() => {
      expect(screen.getByTestId('is-loading')).toHaveTextContent('false');
      expect(screen.getByTestId('is-authenticated')).toHaveTextContent('false');
      expect(screen.getByTestId('user-email')).toHaveTextContent('none');
    });
  });

  it('login sets authenticated user state', async () => {
    authApiMocks.login.mockResolvedValue({
      access_token: 'access-123',
      refresh_token: 'refresh-456',
    });
    authApiMocks.me.mockResolvedValue({
      id: 7,
      email: 'user@example.com',
      username: 'user',
    });

    render(
      <AuthProvider>
        <AuthProbe />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByTestId('is-loading')).toHaveTextContent('false');
    });

    fireEvent.click(screen.getByRole('button', { name: 'login' }));

    await waitFor(() => {
      expect(screen.getByTestId('is-authenticated')).toHaveTextContent('true');
      expect(screen.getByTestId('user-email')).toHaveTextContent('user@example.com');
    });

    expect(authApiMocks.login).toHaveBeenCalledWith({
      email: 'user@example.com',
      password: 'secret',
    });
    expect(authUtilsMocks.setToken).toHaveBeenCalledWith('access-123');
    expect(authUtilsMocks.setRefreshToken).toHaveBeenCalledWith('refresh-456');
    expect(authUtilsMocks.setUserId).toHaveBeenCalledWith(7);
  });

  it('registration opens the session itself, without signing in again', async () => {
    authApiMocks.register.mockResolvedValue({
      access_token: 'access-123',
      refresh_token: 'refresh-456',
    });
    authApiMocks.me.mockResolvedValue({
      id: 7,
      email: 'user@example.com',
      username: 'user',
    });

    render(
      <AuthProvider>
        <AuthProbe />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByTestId('is-loading')).toHaveTextContent('false');
    });

    fireEvent.click(screen.getByRole('button', { name: 'register' }));

    await waitFor(() => {
      expect(screen.getByTestId('is-authenticated')).toHaveTextContent('true');
    });

    expect(authApiMocks.login).not.toHaveBeenCalled();
    expect(authUtilsMocks.setToken).toHaveBeenCalledWith('access-123');
    expect(authUtilsMocks.setRefreshToken).toHaveBeenCalledWith('refresh-456');
    expect(authUtilsMocks.setUserId).toHaveBeenCalledWith(7);
  });

  it('gives the plugin its capability after registration too', async () => {
    pluginBridgeMocks.isPluginEmbed.mockReturnValue(true);
    authApiMocks.register.mockResolvedValue({
      access_token: 'access-123',
      refresh_token: 'refresh-456',
    });
    authApiMocks.me.mockResolvedValue({
      id: 7,
      email: 'user@example.com',
      username: 'user',
    });
    authApiMocks.createPluginSession.mockResolvedValue({
      plugin_token: 'scoped-plugin-token',
      expires_in: 1800,
      token_type: 'bearer',
    });

    render(
      <AuthProvider>
        <AuthProbe />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByTestId('is-loading')).toHaveTextContent('false');
    });

    fireEvent.click(screen.getByRole('button', { name: 'register' }));

    await waitFor(() => {
      expect(pluginBridgeMocks.reportPluginSessionToPlugin).toHaveBeenCalledWith(
        'scoped-plugin-token',
      );
    });
  });

  it('logout clears user state', async () => {
    authApiMocks.login.mockResolvedValue({
      access_token: 'access-123',
      refresh_token: 'refresh-456',
    });
    authApiMocks.me.mockResolvedValue({
      id: 7,
      email: 'user@example.com',
      username: 'user',
    });
    authApiMocks.logout.mockResolvedValue(undefined);

    render(
      <AuthProvider>
        <AuthProbe />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByTestId('is-loading')).toHaveTextContent('false');
    });

    fireEvent.click(screen.getByRole('button', { name: 'login' }));

    await waitFor(() => {
      expect(screen.getByTestId('is-authenticated')).toHaveTextContent('true');
    });

    fireEvent.click(screen.getByRole('button', { name: 'logout' }));

    await waitFor(() => {
      expect(screen.getByTestId('is-authenticated')).toHaveTextContent('false');
      expect(screen.getByTestId('user-email')).toHaveTextContent('none');
    });

    expect(authApiMocks.logout).toHaveBeenCalledWith('refresh-token');
    expect(authUtilsMocks.removeToken).toHaveBeenCalledTimes(1);
  });

  it('loads maintenance mode from /health for guest session', async () => {
    authApiMocks.getMaintenanceStatus.mockResolvedValue({
      maintenance_mode: true,
      message: 'Scheduled maintenance',
    });

    render(
      <AuthProvider>
        <AuthProbe />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByTestId('maintenance-mode')).toHaveTextContent('true');
      expect(screen.getByTestId('maintenance-message')).toHaveTextContent('Scheduled maintenance');
    });

    expect(authApiMocks.getMaintenanceStatus).toHaveBeenCalledTimes(1);
  });

  it('mints a fresh plugin capability for an existing embedded cookie session', async () => {
    authUtilsMocks.isCookieAuthMode.mockReturnValue(true);
    authUtilsMocks.getCsrfToken.mockReturnValue('csrf-session-hint');
    pluginBridgeMocks.isPluginEmbed.mockReturnValue(true);
    authApiMocks.me.mockResolvedValue({
      id: 7,
      email: 'user@example.com',
      username: 'user',
    });
    authApiMocks.createPluginSession.mockResolvedValue({
      plugin_token: 'scoped-plugin-token',
      expires_in: 1800,
      token_type: 'bearer',
    });

    render(
      <AuthProvider>
        <AuthProbe />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByTestId('is-authenticated')).toHaveTextContent('true');
      expect(pluginBridgeMocks.reportPluginSessionToPlugin).toHaveBeenCalledWith(
        'scoped-plugin-token',
      );
    });

    expect(authApiMocks.createPluginSession).toHaveBeenCalledTimes(1);
  });

  it('issues a background key when the plugin has none and revokes it on sign-out', async () => {
    authUtilsMocks.isCookieAuthMode.mockReturnValue(true);
    authUtilsMocks.getCsrfToken.mockReturnValue('csrf-session-hint');
    pluginBridgeMocks.isPluginEmbed.mockReturnValue(true);
    authApiMocks.me.mockResolvedValue({ id: 7, email: 'user@example.com', username: 'user' });
    authApiMocks.createPluginSession.mockResolvedValue({
      plugin_token: 'scoped-plugin-token',
      expires_in: 1800,
      token_type: 'bearer',
    });
    authApiMocks.logout.mockResolvedValue(undefined);
    workstationKeyMocks.create.mockResolvedValue({ id: 31, name: 'OrcaSlicer on PC', key: 'fhw_issued0123456789' });
    workstationKeyMocks.revoke.mockResolvedValue(undefined);

    render(<AuthProvider><AuthProbe /></AuthProvider>);
    await waitFor(() => expect(screen.getByTestId('is-authenticated')).toHaveTextContent('true'));
    await waitFor(() => expect(pluginBridgeMocks.subscribeToWorkstationKeyState).toHaveBeenCalled());
    const state = pluginBridgeMocks.subscribeToWorkstationKeyState.mock.calls.at(-1)![0] as
      (value: { keyId: number | null; name: string }) => void;

    await act(async () => { state({ keyId: null, name: 'OrcaSlicer on PC' }); });
    await waitFor(() => expect(pluginBridgeMocks.reportWorkstationKeyToPlugin)
      .toHaveBeenCalledWith('fhw_issued0123456789', 31));
    expect(workstationKeyMocks.create).toHaveBeenCalledWith('OrcaSlicer on PC');

    await act(async () => { state({ keyId: 31, name: 'OrcaSlicer on PC' }); });
    expect(workstationKeyMocks.create).toHaveBeenCalledTimes(1);

    await act(async () => { await currentAuth.logout(); });
    expect(workstationKeyMocks.revoke).toHaveBeenCalledWith(31);
  });

  it('finishes an interrupted sign-out and does not pick the session up again', async () => {
    // The cookies are still there and the server would still name the person.
    authUtilsMocks.hasSessionCandidate.mockReturnValue(true);
    authUtilsMocks.isLogoutPending.mockReturnValue(true);
    // Whether the server has closed the session by now or could not be reached,
    // this page does not ask who is signed in.
    finishPendingLogout.mockImplementation(async () => {
      authUtilsMocks.isLogoutPending.mockReturnValue(false);
    });
    authApiMocks.me.mockResolvedValue({ id: 7, email: 'user@example.com' });
    render(<AuthProvider><AuthProbe /></AuthProvider>);
    await waitFor(() => expect(currentAuth.isLoading).toBe(false));
    expect(finishPendingLogout).toHaveBeenCalledOnce();
    expect(authApiMocks.me).not.toHaveBeenCalled();
    expect(currentAuth.isAuthenticated).toBe(false);
    expect(currentAuth.unauthenticatedReason).toBeNull();
  });

  it('drops the unfinished sign-out once somebody signs in', async () => {
    authApiMocks.me.mockResolvedValue({ id: 7, email: 'user@example.com' });
    render(<AuthProvider><AuthProbe /></AuthProvider>);
    await waitFor(() => expect(currentAuth.isLoading).toBe(false));
    expect(authUtilsMocks.clearLogoutPending).not.toHaveBeenCalled();
    await act(async () => { await currentAuth.loginWithToken('new-session'); });
    expect(authUtilsMocks.clearLogoutPending).toHaveBeenCalled();
  });

  it('has OrcaSlicer forget the account before the server answers', async () => {
    pluginBridgeMocks.isPluginEmbed.mockReturnValue(true);
    authApiMocks.me.mockResolvedValue({ id: 7, email: 'user@example.com' });
    authApiMocks.createPluginSession.mockResolvedValue({ plugin_token: 'capability', expires_in: 1800 });
    const answer = deferred<undefined>();
    authApiMocks.logout.mockReturnValue(answer.promise);
    render(<AuthProvider><AuthProbe /></AuthProvider>);
    await waitFor(() => expect(currentAuth.isLoading).toBe(false));
    await act(async () => { await currentAuth.loginWithToken('account-a'); });
    let signOut!: Promise<void>;
    await act(async () => { signOut = currentAuth.logout(); });
    await waitFor(() => expect(authApiMocks.logout).toHaveBeenCalledOnce());
    // The panel may be closed right now: the plugin must not hand the session back.
    expect(pluginBridgeMocks.reportLogoutToPlugin).toHaveBeenCalledOnce();
    await act(async () => { answer.resolve(undefined); await signOut; });
    expect(pluginBridgeMocks.reportLogoutToPlugin).toHaveBeenCalledOnce();
  });

  it('does not probe an anonymous cookie browser without a session hint', async () => {
    authUtilsMocks.isCookieAuthMode.mockReturnValue(true);
    authApiMocks.me.mockRejectedValue({ response: { status: 401 } });
    render(<AuthProvider><AuthProbe /></AuthProvider>);
    await waitFor(() => expect(currentAuth.isLoading).toBe(false));
    expect(authApiMocks.me).not.toHaveBeenCalled();
    expect(authApiMocks.getMaintenanceStatus).toHaveBeenCalledOnce();
  });

  it('records an expired session when a bootstrap candidate is definitively rejected', async () => {
    authUtilsMocks.hasSessionCandidate.mockReturnValue(true);
    authApiMocks.me.mockRejectedValue({ response: { status: 401 } });
    render(<AuthProvider><AuthProbe /></AuthProvider>);
    await waitFor(() => expect(currentAuth.isLoading).toBe(false));
    expect(currentAuth.unauthenticatedReason).toBe('session_expired');
    expect(currentAuth.isAuthenticated).toBe(false);
  });

  it('invalidates the current admin and cached data on expiry, then clears the reason after sign-in', async () => {
    authUtilsMocks.hasSessionCandidate.mockReturnValue(true);
    authApiMocks.me.mockResolvedValue({ id: 7, role: 'admin', email: 'admin@example.com' });
    render(<AuthProvider><AuthProbe /></AuthProvider>);
    await waitFor(() => expect(currentAuth.user?.id).toBe(7));
    queryClient.setQueryData(['admin-users'], ['private']);
    act(() => window.dispatchEvent(new CustomEvent('authSessionExpired', { detail: { hadSessionCandidate: true } })));
    expect(currentAuth.user).toBeNull();
    expect(currentAuth.unauthenticatedReason).toBe('session_expired');
    expect(queryClient.getQueryData(['admin-users'])).toBeUndefined();
    await act(async () => { await currentAuth.logout(); });
    expect(currentAuth.unauthenticatedReason).toBeNull();
    act(() => window.dispatchEvent(new CustomEvent('authSessionExpired', { detail: { hadSessionCandidate: true } })));
    await act(async () => { await currentAuth.loginWithToken('new-session'); });
    expect(currentAuth.unauthenticatedReason).toBeNull();
  });

  it('does not label a guest or rejected sign-in as expired', async () => {
    render(<AuthProvider><AuthProbe /></AuthProvider>);
    await waitFor(() => expect(currentAuth.isLoading).toBe(false));
    act(() => window.dispatchEvent(new CustomEvent('authSessionExpired', { detail: { hadSessionCandidate: false } })));
    authApiMocks.login.mockRejectedValue({ response: { status: 401 } });
    await act(async () => { await currentAuth.login('guest@example.com', 'wrong').catch(() => {}); });
    expect(currentAuth.unauthenticatedReason).toBeNull();
  });

  it('cannot restore a delayed bootstrap response after logout', async () => {
    authUtilsMocks.isCookieAuthMode.mockReturnValue(true);
    authUtilsMocks.getCsrfToken.mockReturnValue('csrf-session-hint');
    const oldMe = deferred<unknown>();
    authApiMocks.me.mockReturnValue(oldMe.promise);
    authApiMocks.logout.mockResolvedValue(undefined);
    render(<AuthProvider><AuthProbe /></AuthProvider>);
    await waitFor(() => expect(authApiMocks.me).toHaveBeenCalledOnce());
    await act(async () => { await currentAuth.logout(); });
    await act(async () => { oldMe.resolve({ id: 7, email: 'old@example.com' }); });
    expect(currentAuth.isAuthenticated).toBe(false);
    expect(currentAuth.isLoading).toBe(false);
  });

  it('isolates cached and in-flight private queries when the account changes', async () => {
    authApiMocks.me.mockResolvedValue({ id: 7, email: 'old@example.com' });
    authApiMocks.logout.mockResolvedValue(undefined);
    render(<AuthProvider><AuthProbe /></AuthProvider>);
    await waitFor(() => expect(currentAuth.isLoading).toBe(false));
    await act(async () => { await currentAuth.loginWithToken('account-a'); });
    queryClient.setQueryData(['physical-printers'], [{ name: 'private-account-a' }]);
    const pending = deferred<string>();
    const request = queryClient.fetchQuery({ queryKey: ['pending-private'], queryFn: () => pending.promise }).catch(() => undefined);
    await act(async () => { await currentAuth.logout(); });
    expect(queryClient.getQueryData(['physical-printers'])).toBeUndefined();
    authApiMocks.me.mockResolvedValue({ id: 8, email: 'new@example.com' });
    await act(async () => { await currentAuth.loginWithToken('account-b'); });
    await act(async () => { pending.resolve('private-account-a'); await request; });
    expect(currentAuth.user?.id).toBe(8);
    expect(queryClient.getQueryData(['physical-printers'])).toBeUndefined();
    expect(queryClient.getQueryData(['pending-private'])).toBeUndefined();
  });

  it('does not report a late plugin capability after logout', async () => {
    pluginBridgeMocks.isPluginEmbed.mockReturnValue(true);
    const capability = deferred<unknown>();
    authApiMocks.me.mockResolvedValue({ id: 7, email: 'old@example.com' });
    authApiMocks.createPluginSession.mockReturnValue(capability.promise);
    authApiMocks.logout.mockResolvedValue(undefined);
    render(<AuthProvider><AuthProbe /></AuthProvider>);
    await waitFor(() => expect(currentAuth.isLoading).toBe(false));
    await act(async () => { await currentAuth.loginWithToken('account-a'); });
    await act(async () => { await currentAuth.logout(); });
    await act(async () => { capability.resolve({ plugin_token: 'obsolete-capability', expires_in: 1800 }); });
    expect(pluginBridgeMocks.reportPluginSessionToPlugin).not.toHaveBeenCalled();
  });

  it('preserves same-account caches and credentials on a temporary session check failure', async () => {
    authUtilsMocks.hasSessionCandidate.mockReturnValue(true);
    authApiMocks.me.mockResolvedValue({ id: 7, email: 'same@example.com' });
    render(<AuthProvider><AuthProbe /></AuthProvider>);
    await waitFor(() => expect(currentAuth.user?.id).toBe(7));
    queryClient.setQueryData(['physical-printers'], ['same-account']);
    await act(async () => { await currentAuth.refreshUser(); });
    expect(queryClient.getQueryData(['physical-printers'])).toEqual(['same-account']);
    const log = vi.spyOn(console, 'error').mockImplementation(() => {});
    authApiMocks.me.mockRejectedValue({ response: { status: 500 } });
    await act(async () => { await currentAuth.refreshUser(); });
    expect(currentAuth.user?.id).toBe(7);
    expect(authUtilsMocks.removeToken).not.toHaveBeenCalled();
    expect(log).toHaveBeenCalledOnce();
    log.mockRestore();
  });

  it.each(['success', 'failure'])('ignores stale refreshUser %s after switching accounts', async (outcome) => {
    authUtilsMocks.hasSessionCandidate.mockReturnValue(true);
    authApiMocks.me.mockResolvedValue({ id: 7, email: 'old@example.com' });
    render(<AuthProvider><AuthProbe /></AuthProvider>);
    await waitFor(() => expect(currentAuth.user?.id).toBe(7));
    const old = deferred<unknown>();
    authApiMocks.me.mockReturnValueOnce(old.promise);
    const pending = currentAuth.refreshUser();
    authApiMocks.me.mockResolvedValue({ id: 8, email: 'new@example.com' });
    await act(async () => { await currentAuth.loginWithToken('new-account'); });
    authUtilsMocks.removeToken.mockClear();
    await act(async () => {
      if (outcome === 'success') old.resolve({ id: 7, email: 'old@example.com' });
      else old.reject({ response: { status: 401 } });
      await pending;
    });
    expect(currentAuth.user?.id).toBe(8);
    expect(authUtilsMocks.removeToken).not.toHaveBeenCalled();
  });

  it('does not establish a superseded login after logout', async () => {
    const login = deferred<unknown>();
    authApiMocks.login.mockReturnValue(login.promise);
    authApiMocks.logout.mockResolvedValue(undefined);
    render(<AuthProvider><AuthProbe /></AuthProvider>);
    await waitFor(() => expect(currentAuth.isLoading).toBe(false));
    let pending!: Promise<unknown>;
    act(() => { pending = currentAuth.login('old@example.com', 'password').catch((error) => error); });
    await act(async () => { await currentAuth.logout(); });
    await act(async () => { login.resolve({ access_token: 'obsolete' }); await pending; });
    expect(currentAuth.isAuthenticated).toBe(false);
    expect(authUtilsMocks.setToken).not.toHaveBeenCalled();
  });

  it('invalidates older session checks when /me confirms a different account', async () => {
    authUtilsMocks.hasSessionCandidate.mockReturnValue(true);
    authApiMocks.me.mockResolvedValue({ id: 7, email: 'a@example.com' });
    render(<AuthProvider><AuthProbe /></AuthProvider>);
    await waitFor(() => expect(currentAuth.user?.id).toBe(7));
    const old = deferred<unknown>();
    authApiMocks.me.mockReturnValueOnce(old.promise).mockResolvedValueOnce({ id: 8, email: 'b@example.com' });
    const pending = currentAuth.refreshUser();
    await act(async () => { await currentAuth.refreshUser(); });
    await act(async () => { old.resolve({ id: 7, email: 'a@example.com' }); await pending; });
    expect(currentAuth.user?.id).toBe(8);
  });

  it('keeps an active public query usable after identity changes', async () => {
    const fetchPublic = vi.fn().mockResolvedValue('catalog-v1');
    function PublicProbe() {
      const { data } = useQuery({ queryKey: ['public-catalog'], queryFn: fetchPublic });
      return <div data-testid="public-catalog">{data}</div>;
    }
    authApiMocks.me.mockResolvedValue({ id: 7, email: 'account@example.com' });
    render(<AuthProvider><AuthProbe /><PublicProbe /></AuthProvider>);
    await waitFor(() => expect(screen.getByTestId('public-catalog')).toHaveTextContent('catalog-v1'));
    await waitFor(() => expect(currentAuth.isLoading).toBe(false));
    await act(async () => { await currentAuth.loginWithToken('account'); });
    fetchPublic.mockResolvedValue('catalog-v2');
    await act(async () => { await queryClient.invalidateQueries({ queryKey: ['public-catalog'] }); });
    await waitFor(() => expect(screen.getByTestId('public-catalog')).toHaveTextContent('catalog-v2'));
  });

  it('still restores an Orca token injected after bootstrap starts', async () => {
    authUtilsMocks.isOrcaEmbedded.mockReturnValue(true);
    authApiMocks.me.mockResolvedValue({ id: 7, email: 'orca@example.com' });
    render(<AuthProvider><AuthProbe /></AuthProvider>);
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 150)); });
    expect(authApiMocks.me).not.toHaveBeenCalled();
    authUtilsMocks.getToken.mockReturnValue('injected-orca-token');
    await waitFor(() => expect(currentAuth.user?.id).toBe(7));
    expect(authApiMocks.me).toHaveBeenCalledOnce();
  });

  it('does not refetch an active private query as a guest during logout', async () => {
    const accounts: Array<number | undefined> = [];
    function PrivateProbe() {
      const { user } = useAuth();
      const { data } = useQuery({
        queryKey: ['physical-printers'],
        enabled: Boolean(user), staleTime: 60_000,
        queryFn: async () => { accounts.push(user?.id); return [`printer-${user?.id}`]; },
      });
      return <div data-testid="private-printers">{data?.join(',')}</div>;
    }
    authApiMocks.me.mockResolvedValue({ id: 7, email: 'a@example.com' });
    authApiMocks.logout.mockResolvedValue(undefined);
    render(<AuthProvider><AuthProbe /><PrivateProbe /></AuthProvider>);
    await waitFor(() => expect(currentAuth.isLoading).toBe(false));
    await act(async () => { await currentAuth.loginWithToken('account-a'); });
    await waitFor(() => expect(screen.getByTestId('private-printers')).toHaveTextContent('printer-7'));
    await act(async () => { await currentAuth.logout(); });
    expect(accounts).not.toContain(undefined);
    expect(screen.getByTestId('private-printers')).toBeEmptyDOMElement();
    authApiMocks.me.mockResolvedValue({ id: 8, email: 'b@example.com' });
    await act(async () => { await currentAuth.loginWithToken('account-b'); });
    await waitFor(() => expect(screen.getByTestId('private-printers')).toHaveTextContent('printer-8'));
    expect(accounts).not.toContain(undefined);
  });
});
