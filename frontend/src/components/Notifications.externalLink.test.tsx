import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import i18next from 'i18next';
import { MemoryRouter } from 'react-router-dom';
import { expect, it, vi } from 'vitest';

import en from '../locales/en/translation.json';
import type { Notification } from '../types/api';

const i18n = vi.hoisted(() => ({ instance: null as null | typeof import('i18next').default }));
const mocks = vi.hoisted(() => ({ listFeed: vi.fn(), openInBrowser: vi.fn() }));

i18n.instance = i18next.createInstance();
void i18n.instance.init({ lng: 'en', resources: { en: { translation: en } }, initImmediate: false });

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: i18n.instance!.t.bind(i18n.instance), i18n: i18n.instance }),
}));
vi.mock('../api/client', () => ({
  notificationsAPI: { listFeed: (...args: unknown[]) => mocks.listFeed(...args) },
}));
vi.mock('../contexts/AuthContext', () => ({
  useAuth: () => ({ user: { id: 7 }, refreshUser: vi.fn() }),
}));
vi.mock('../utils/pluginBridge', async (importOriginal) => ({
  ...await importOriginal<typeof import('../utils/pluginBridge')>(),
  openExternalUrlInBrowser: mocks.openInBrowser,
}));

import { Notifications } from './Notifications';

const announcement: Notification = {
  id: 1,
  user_id: 7,
  type: 'admin_message',
  title: 'Release notes',
  message: 'Read about the release',
  link: 'example.com/news',
  extra_data: null,
  read: true,
  read_at: null,
  created_at: '2026-12-24T10:00:00Z',
};

// The OrcaSlicer panel has no way back from a foreign page that replaced it.
it('hands a link to another site over to the browser of OrcaSlicer', async () => {
  mocks.listFeed.mockResolvedValue({ items: [announcement], next_cursor: null, unread_count: 0 });
  mocks.openInBrowser.mockReturnValue(true);
  const before = window.location.href;
  render(
    <MemoryRouter>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <Notifications />
      </QueryClientProvider>
    </MemoryRouter>,
  );

  fireEvent.click(screen.getByRole('button', { name: en.notifications.title }));
  fireEvent.click(await screen.findByText('Release notes'));

  await waitFor(() => expect(mocks.openInBrowser).toHaveBeenCalledTimes(1));
  expect(mocks.openInBrowser.mock.calls[0][0].href).toBe('https://example.com/news');
  expect(window.location.href).toBe(before);
});
