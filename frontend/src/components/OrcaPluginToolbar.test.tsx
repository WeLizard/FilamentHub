import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

vi.mock('../hooks/usePluginDeveloperMode', () => ({
  usePluginDeveloperMode: () => false,
}));

vi.mock('../utils/pluginBridge', () => ({
  openSitePathInBrowser: vi.fn(),
  requestPluginProfileSync: vi.fn(),
  requestPluginRecovery: vi.fn(),
}));

vi.mock('../utils/problemReport', () => ({ openProblemReport: vi.fn() }));
vi.mock('./Toast', () => ({ toast: { error: vi.fn() } }));

import { OrcaPluginToolbar } from './OrcaPluginToolbar';
import { openSitePathInBrowser } from '../utils/pluginBridge';
import { toast } from './Toast';

function LocationProbe() {
  const location = useLocation();
  return <output data-testid="location">{`${location.pathname}${location.search}${location.hash}`}</output>;
}

function renderToolbar(initialEntry: string, initialState?: unknown) {
  const url = new URL(initialEntry, 'http://localhost');
  const onLogout = vi.fn();
  render(
    <MemoryRouter
      initialEntries={[{
        pathname: url.pathname,
        search: url.search,
        hash: url.hash,
        state: initialState,
      }]}
    >
      <OrcaPluginToolbar
        authenticated
        accountName="account"
        accountStats="presets: 4"
        onLogin={vi.fn()}
        onLogout={onLogout}
      />
      <LocationProbe />
    </MemoryRouter>,
  );
  return { onLogout };
}

describe('OrcaPluginToolbar account menu', () => {
  // Sign out has no button of its own: if the menu stops opening, nobody can
  // leave the account inside OrcaSlicer.
  it('signs out through the menu the account name opens', () => {
    const { onLogout } = renderToolbar('/embed?tab=spools#bridge-session=abc123');

    expect(screen.queryByText('layout.nav_logout')).not.toBeInTheDocument();

    // The counter stands next to the name; the button is the name alone.
    expect(screen.getByTestId('orca-plugin-account-stats')).toHaveTextContent('presets: 4');

    fireEvent.click(screen.getByRole('button', { name: 'account' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'layout.nav_logout' }));

    expect(onLogout).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });

  it('closes on Escape and on a click elsewhere without signing out', () => {
    const { onLogout } = renderToolbar('/embed?tab=spools#bridge-session=abc123');
    const account = screen.getByRole('button', { name: 'account' });

    fireEvent.click(account);
    fireEvent.keyDown(screen.getByRole('menu'), { key: 'Escape' });
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();

    fireEvent.click(account);
    fireEvent.mouseDown(screen.getByTestId('location'));
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(onLogout).not.toHaveBeenCalled();
  });
});

describe('OrcaPluginToolbar inventory navigation', () => {
  it('places My Spools first and preserves the plugin bridge hash when opening the inventory', () => {
    renderToolbar('/wiki/articles/example?source=plugin&lng=ru#bridge-session=abc123');

    const accountGroup = screen.getByTestId('orca-plugin-account-group');
    const firstDestination = accountGroup.nextElementSibling;
    expect(firstDestination).toHaveTextContent('layout.plugin_nav_spools');

    fireEvent.click(screen.getByRole('button', { name: 'layout.plugin_nav_spools' }));

    expect(screen.getByTestId('location')).toHaveTextContent(
      '/embed?tab=spools&lng=ru#bridge-session=abc123',
    );
  });

  it('preserves the bridge hash when navigating to a deep link in another plugin section', () => {
    renderToolbar('/profile?tab=presets#bridge-session=abc123');

    fireEvent.click(screen.getByRole('button', { name: 'layout.nav_wiki' }));

    expect(screen.getByTestId('location')).toHaveTextContent('/wiki#bridge-session=abc123');
  });

  it('marks the profile destination as active after its tab query is consumed', () => {
    renderToolbar('/profile?tab=spools&lng=ru#bridge-session=abc123');

    expect(screen.getByRole('button', { name: 'layout.nav_profile' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(screen.getByRole('button', { name: 'layout.plugin_nav_spools' })).not.toHaveAttribute(
      'aria-current',
    );
  });

  it('marks the default plugin inventory route as the active first destination', () => {
    renderToolbar('/embed#bridge-session=abc123');

    expect(screen.getByRole('button', { name: 'layout.plugin_nav_spools' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(screen.getByRole('button', { name: 'layout.nav_catalog' })).not.toHaveAttribute(
      'aria-current',
    );
  });

  it('keeps catalog reachable by selecting its explicit plugin destination', () => {
    renderToolbar('/profile?tab=spools&lng=ru#bridge-session=abc123');

    fireEvent.click(screen.getByRole('button', { name: 'layout.nav_catalog' }));

    expect(screen.getByTestId('location')).toHaveTextContent(
      '/embed/catalog?lng=ru#bridge-session=abc123',
    );
  });

  it('opens the site through the plugin bridge without changing the embedded route', () => {
    vi.mocked(openSitePathInBrowser).mockReturnValue(true);
    renderToolbar('/wiki/articles/example?source=plugin#bridge-session=abc123');

    fireEvent.click(screen.getByRole('button', { name: 'layout.plugin_open_site' }));

    expect(openSitePathInBrowser).toHaveBeenCalledWith('/');
    expect(screen.getByTestId('location')).toHaveTextContent(
      '/wiki/articles/example?source=plugin#bridge-session=abc123',
    );
    expect(toast.error).not.toHaveBeenCalled();
  });

  it('shows an error if the plugin bridge cannot open the site', () => {
    vi.mocked(openSitePathInBrowser).mockReturnValue(false);
    render(
      <MemoryRouter initialEntries={['/embed']}>
        <OrcaPluginToolbar
          authenticated={false}
          accountName={null}
          accountStats={null}
          onLogin={vi.fn()}
          onLogout={vi.fn()}
        />
        <LocationProbe />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole('button', { name: 'layout.plugin_open_site' }));

    expect(openSitePathInBrowser).toHaveBeenCalledWith('/');
    expect(toast.error).toHaveBeenCalledWith('layout.plugin_open_site_failed');
    expect(screen.getByTestId('location')).toHaveTextContent('/embed');
  });
});

describe('OrcaPluginToolbar embedded back navigation', () => {
  it('shows the back control alongside the nickname on a nested plugin page', () => {
    renderToolbar('/profile?tab=settings&lng=ru#bridge-session=abc123');

    expect(screen.getByText('account')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'layout.plugin_back' })).toBeInTheDocument();
  });

  it('keeps the nickname and hides the back control on the plugin home', () => {
    renderToolbar('/embed?tab=spools&lng=ru#bridge-session=abc123');

    expect(screen.getByText('account')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'layout.plugin_back' })).not.toBeInTheDocument();
  });

  it('returns to the previous internal plugin route and keeps the bridge binding', () => {
    renderToolbar('/wiki?lng=ru#bridge-session=abc123', {
      pluginReturnTo: { pathname: '/profile', search: '?tab=presets', hash: '#bridge-session=abc123' },
    });

    fireEvent.click(screen.getByRole('button', { name: 'layout.plugin_back' }));

    expect(screen.getByTestId('location')).toHaveTextContent(
      '/profile?tab=presets&lng=ru#bridge-session=abc123',
    );
  });

  it('falls back to the embedded inventory when a nested page is opened directly', () => {
    renderToolbar('/wiki/articles/getting-started?lng=ru#bridge-session=abc123');

    fireEvent.click(screen.getByRole('button', { name: 'layout.plugin_back' }));

    expect(screen.getByTestId('location')).toHaveTextContent(
      '/embed?tab=spools&lng=ru#bridge-session=abc123',
    );
  });

  it('ignores a non-internal return hint and falls back to the embedded inventory', () => {
    renderToolbar('/profile?tab=settings&lng=ru#bridge-session=abc123', {
      pluginReturnTo: { pathname: 'https://evil.example/steal', search: '', hash: '' },
    });

    fireEvent.click(screen.getByRole('button', { name: 'layout.plugin_back' }));

    expect(screen.getByTestId('location')).toHaveTextContent(
      '/embed?tab=spools&lng=ru#bridge-session=abc123',
    );
  });

  it('shows the back escape even on non-plugin site routes like /about', () => {
    renderToolbar('/about?lng=ru#bridge-session=abc123');

    const backBtn = screen.getByRole('button', { name: 'layout.plugin_back' });
    expect(backBtn).toBeInTheDocument();

    fireEvent.click(backBtn);
    expect(screen.getByTestId('location')).toHaveTextContent(
      '/embed?tab=spools&lng=ru#bridge-session=abc123',
    );
  });
});
