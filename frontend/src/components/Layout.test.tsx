import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { AuthModal } from './AuthModal';
import { Layout } from './Layout';
import { subscribeToProblemReport } from '../utils/problemReport';

const { scanQr, authState, pluginBridgeState } = vi.hoisted(() => ({
  scanQr: vi.fn(),
  authState: {
    user: null as null | { id: number; username: string; role: string },
    login: vi.fn(), register: vi.fn(), logout: vi.fn(),
  },
  pluginBridgeState: { embed: false, direct: false, developerMode: false },
}));

vi.mock('react-i18next', () => {
  const t = (key: string) => key;
  return { useTranslation: () => ({ t, i18n: { language: 'en' } }) };
});

vi.mock('../contexts/AuthContext', () => ({
  useAuth: () => authState,
}));

vi.mock('../api/client', () => ({
  authAPI: {
    getPresetsStats: vi.fn().mockResolvedValue({ total_presets: 0, synced_presets: 0 }),
    getLegalRequirements: vi.fn().mockResolvedValue({ legal_pack: 'default' }),
    getAuthMethods: vi.fn().mockResolvedValue({ oauth_providers: [], registration_captcha: 'disabled' }),
  },
  qrAPI: { scan: scanQr },
}));

vi.mock('../utils/pluginBridge', () => ({
  isDirectPluginHost: () => pluginBridgeState.direct,
  isPluginEmbed: () => pluginBridgeState.embed,
  reportAuthStateToPlugin: vi.fn(),
  startPluginOAuth: vi.fn(),
  requestPluginProfileSync: vi.fn().mockResolvedValue({}),
  requestPluginRecovery: vi.fn(),
  requestPluginCapabilities: vi.fn(),
  subscribeToPluginCapabilities: () => vi.fn(),
  isPluginDeveloperMode: () => pluginBridgeState.developerMode,
}));

vi.mock('./Captcha', () => ({ Recaptcha: () => null }));
vi.mock('../utils/recaptcha', () => ({ getRecaptchaToken: vi.fn() }));
vi.mock('./ForgotPasswordModal', () => ({ ForgotPasswordModal: () => null }));
vi.mock('./EmbedDebugOverlay', () => ({ EmbedDebugOverlay: () => null }));
vi.mock('./FeedbackModal', () => ({ FeedbackModal: () => null }));
vi.mock('./LanguageSwitcher', () => ({ LanguageSwitcher: () => null }));
vi.mock('./Notifications', () => ({ Notifications: () => null }));
vi.mock('./QrScannerModal', () => ({
  QrScannerModal: ({ onDetected }: { onDetected: (value: string) => Promise<boolean> }) => (
    <button type="button" onClick={() => void onDetected('https://filamenthub.ru/qr/FH-TEST')}>
      detect-qr
    </button>
  ),
}));
vi.mock('./QrScanResultModal', () => ({
  QrScanResultModal: ({
    result,
    onAddSpool,
  }: {
    result: { filament: { id: number } };
    onAddSpool: (placement: 'shelf' | 'printer') => void;
  }) => (
    <div data-testid="qr-scan-result">
      {result.filament.id}
      <button type="button" onClick={() => onAddSpool('printer')}>add-to-printer</button>
    </div>
  ),
}));

const LocationProbe = () => {
  const location = useLocation();
  return <span data-testid="location">{`${location.pathname}${location.search}`}</span>;
};

describe('Layout', () => {
  beforeEach(() => {
    authState.user = null;
    authState.login.mockReset();
    pluginBridgeState.embed = false;
    pluginBridgeState.direct = false;
    pluginBridgeState.developerMode = false;
  });

  it('keeps the registration draft when an invitation page hides and reopens its dialog', async () => {
    const form = (isOpen: boolean) => <MemoryRouter><AuthModal isOpen={isOpen} onClose={vi.fn()} /></MemoryRouter>;
    const view = render(form(true));
    fireEvent.click(await screen.findByText('authModal.tab_register'));
    const email = await screen.findByPlaceholderText('authModal.placeholder_email');
    fireEvent.change(email, { target: { value: 'invite@example.test' } });
    view.rerender(form(false));
    expect(screen.queryByPlaceholderText('authModal.placeholder_email')).toBeNull();
    view.rerender(form(true));
    expect(await screen.findByPlaceholderText('authModal.placeholder_email')).toHaveValue('invite@example.test');
  });

  const renderReturnLogin = () => {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const tree = () => (
      <MemoryRouter initialEntries={['/?auth=login&return_url=%2Fprofile%3Ftab%3Dspools']}>
        <QueryClientProvider client={queryClient}>
          <Layout><LocationProbe /></Layout>
        </QueryClientProvider>
      </MemoryRouter>
    );
    const view = render(tree());
    const commitUser = () => {
      authState.user = { id: 7, username: 'return-user', role: 'user' };
      view.rerender(tree());
    };
    authState.login.mockImplementation(async () => { commitUser(); });
    return { commitUser };
  };

  it('returns to the requested page after successful login before the user render commits', async () => {
    renderReturnLogin();
    const email = await screen.findByPlaceholderText('authModal.placeholder_email_or_login');
    await waitFor(() => expect(screen.getByTestId('location').textContent).toBe('/'));
    fireEvent.change(email, { target: { value: 'return@example.test' } });
    fireEvent.change(screen.getByPlaceholderText('authModal.placeholder_password'), { target: { value: 'password' } });
    fireEvent.submit(email.closest('form')!);
    await waitFor(() => expect(screen.getByTestId('location').textContent).toBe('/profile?tab=spools'));
  });

  it('discards the return page when login is cancelled', async () => {
    const { commitUser } = renderReturnLogin();
    await screen.findByPlaceholderText('authModal.placeholder_email_or_login');
    await waitFor(() => expect(screen.getByTestId('location').textContent).toBe('/'));
    fireEvent.keyDown(document, { key: 'Escape' });
    act(() => commitUser());
    expect(screen.getByTestId('location').textContent).toBe('/');
  });

  it('keeps the steady-state background free from perpetual animation', () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const { container } = render(
      <MemoryRouter>
        <QueryClientProvider client={queryClient}>
          <Layout><LocationProbe /></Layout>
        </QueryClientProvider>
      </MemoryRouter>,
    );

    expect(container.querySelectorAll('[class*="animate-"]')).toHaveLength(0);
    expect(container.querySelector('[aria-hidden="true"]')).toBeInTheDocument();
  });

  it('bounds the shared page canvas and applies safe-area gutters', () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const { container } = render(
      <MemoryRouter>
        <QueryClientProvider client={queryClient}>
          <Layout><div>page content</div></Layout>
        </QueryClientProvider>
      </MemoryRouter>,
    );

    expect(container.querySelector('.app-shell')).toHaveClass('min-w-0', 'w-full');
    expect(container.querySelector('header')).toHaveClass('app-shell-safe-top');
    expect(container.querySelector('header > div')).toHaveClass('app-shell-gutter');
    expect(container.querySelector('main')).toHaveClass('app-shell-gutter', 'min-w-0', 'w-full');
    expect(container.querySelector('footer')).toHaveClass('app-shell-safe-bottom');
  });

  it('shows the compact plugin toolbar instead of normal site chrome in Orca Pages', () => {
    pluginBridgeState.embed = true;
    pluginBridgeState.direct = true;
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    const { container } = render(
      <MemoryRouter>
        <QueryClientProvider client={queryClient}>
          <Layout><div>embedded catalog</div></Layout>
        </QueryClientProvider>
      </MemoryRouter>,
    );

    expect(screen.getByTestId('orca-plugin-toolbar')).toBeInTheDocument();
    expect(container.querySelector('footer')).not.toBeInTheDocument();
    expect(screen.queryByText('layout.beta.badge')).not.toBeInTheDocument();
  });

  it('keeps the account name, with sign-out in its menu, on the left of the Orca toolbar', () => {
    authState.user = { id: 7, username: 'return-user', role: 'user' };
    pluginBridgeState.embed = true;
    pluginBridgeState.direct = true;
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    render(
      <MemoryRouter>
        <QueryClientProvider client={queryClient}>
          <Layout><div>embedded catalog</div></Layout>
        </QueryClientProvider>
      </MemoryRouter>,
    );

    const accountGroup = screen.getByTestId('orca-plugin-account-group');
    expect(accountGroup).toHaveClass('mr-auto');
    const account = screen.getByRole('button', { name: 'return-user' });
    expect(accountGroup).toContainElement(account);
    // Sign-out has no button of its own: it is the item of the account menu.
    expect(screen.queryByText(/layout.nav_logout/)).not.toBeInTheDocument();
    fireEvent.click(account);
    expect(accountGroup).toContainElement(screen.getByRole('menuitem', { name: /layout.nav_logout/ }));
    expect(accountGroup.nextElementSibling).toBe(screen.getByRole('button', { name: /layout.plugin_nav_spools/ }));
    expect(screen.getByRole('button', { name: /layout.nav_catalog/ })).toBeInTheDocument();
  });

  it('offers a problem report to signed-in users in plugin developer mode', () => {
    const reports = vi.fn();
    const unsubscribe = subscribeToProblemReport(reports);
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    pluginBridgeState.embed = true;
    pluginBridgeState.direct = true;
    const renderToolbar = () => render(
      <MemoryRouter>
        <QueryClientProvider client={queryClient}>
          <Layout><div>embedded catalog</div></Layout>
        </QueryClientProvider>
      </MemoryRouter>,
    );

    const guest = renderToolbar();
    expect(screen.queryByRole('button', { name: 'layout.plugin_report_problem' })).not.toBeInTheDocument();
    guest.unmount();

    authState.user = { id: 7, username: 'return-user', role: 'user' };
    const regular = renderToolbar();
    expect(screen.queryByRole('button', { name: 'layout.plugin_report_problem' })).not.toBeInTheDocument();
    regular.unmount();

    pluginBridgeState.developerMode = true;
    renderToolbar();
    fireEvent.click(screen.getByRole('button', { name: 'layout.plugin_report_problem' }));

    expect(reports).toHaveBeenCalledWith({});
    unsubscribe();
  });

  it('keeps all primary mobile actions in the header without decorative crowding', () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <MemoryRouter>
        <QueryClientProvider client={queryClient}>
          <Layout><LocationProbe /></Layout>
        </QueryClientProvider>
      </MemoryRouter>,
    );

    const menuButton = screen.getByRole('button', { name: 'layout.nav_menu' });
    expect(menuButton).toHaveClass('h-11', 'w-11');
    expect(menuButton).toHaveAttribute('aria-expanded', 'false');
    const headerScanButton = screen.getAllByRole('button', { name: 'qrScanner.open' }).find(
      (button) => button.parentElement?.classList.contains('xl:hidden'),
    );
    expect(headerScanButton).toHaveClass('flex', 'h-11', 'w-11');
    expect(headerScanButton).not.toHaveClass('hidden');
    expect(screen.getByText('layout.beta.badge').closest('.group')).toHaveClass(
      'hidden',
      'sm:block',
    );

    fireEvent.click(menuButton);

    expect(menuButton).toHaveAttribute('aria-expanded', 'true');
    const mobileNavigation = screen.getByRole('navigation', { name: 'layout.nav_menu' });
    expect(mobileNavigation).toHaveClass('app-shell-gutter');
    expect(mobileNavigation).not.toContainElement(headerScanButton ?? null);
  });

  it('marks the active destination in desktop and mobile navigation', () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <MemoryRouter initialEntries={['/wiki']}>
        <QueryClientProvider client={queryClient}>
          <Layout><LocationProbe /></Layout>
        </QueryClientProvider>
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole('button', { name: 'layout.nav_menu' }));

    expect(screen.getAllByRole('link', { name: 'layout.nav_wiki' })).toHaveLength(2);
    screen.getAllByRole('link', { name: 'layout.nav_wiki' }).forEach((link) => {
      expect(link).toHaveAttribute('aria-current', 'page');
    });
    screen.getAllByRole('link', { name: 'layout.nav_catalog' }).forEach((link) => {
      expect(link).not.toHaveAttribute('aria-current');
    });
  });

  it('shows the recognition result before a follow-up action', async () => {
    scanQr.mockResolvedValueOnce({
      filament: { id: 42, brand_name: 'QR Brand', name: 'Exact PLA' },
      preset_added: false,
      preset: null,
      preset_saved: null,
      preset_sync_enabled: null,
    });
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <MemoryRouter>
        <QueryClientProvider client={queryClient}>
          <Layout><LocationProbe /></Layout>
        </QueryClientProvider>
      </MemoryRouter>,
    );

    fireEvent.click(screen.getAllByRole('button', { name: 'qrScanner.open' })[0]);
    fireEvent.click(await screen.findByRole('button', { name: 'detect-qr' }));

    expect(await screen.findByTestId('qr-scan-result')).toHaveTextContent('42');
    expect(scanQr).toHaveBeenCalledWith('FH-TEST');
    fireEvent.click(screen.getByRole('button', { name: 'add-to-printer' }));
    expect(screen.getByTestId('location')).toHaveTextContent(
      '/profile?tab=spools&add_spool=1&filament_id=42&source=qr&placement=printer',
    );
  });
});
