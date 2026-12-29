import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import { clearPluginOAuthHandoff, readPluginOAuthHandoff } from '../utils/pluginBridge';
import { OAuthPluginStartPage } from './OAuthPluginStartPage';

const api = vi.hoisted(() => ({ authorizePluginOAuthFlow: vi.fn() }));

vi.mock('../api/client', () => ({ authAPI: api }));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en', resolvedLanguage: 'en' } }),
}));

describe('OAuthPluginStartPage', () => {
  // Whoever created the flow polls for its session. A link someone sent must
  // not reach the provider, and so sign the visitor into their OrcaSlicer,
  // without the visitor saying so.
  it('goes to the provider only after the visitor confirms', async () => {
    clearPluginOAuthHandoff();
    api.authorizePluginOAuthFlow.mockResolvedValue({ url: '#provider', state: 's', expires_in: 600 });
    const address = `/oauth/plugin-start/google?flow=${'f'.repeat(32)}`;
    window.history.replaceState(null, '', address);
    render(
      <MemoryRouter initialEntries={[address]}>
        <Routes>
          <Route path="/oauth/plugin-start/:provider" element={<OAuthPluginStartPage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText('pluginOAuth.confirmWarning')).toBeInTheDocument();
    expect(api.authorizePluginOAuthFlow).not.toHaveBeenCalled();
    expect(window.location.search).toBe('');
    expect(readPluginOAuthHandoff()).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'pluginOAuth.confirmButton' }));
    await waitFor(() => expect(api.authorizePluginOAuthFlow).toHaveBeenCalledWith('f'.repeat(32), 'google'));
    expect(readPluginOAuthHandoff()?.flowId).toBe('f'.repeat(32));
    clearPluginOAuthHandoff();
  });
});
