import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { DeleteAccountModal } from './DeleteAccountModal';

const mocks = vi.hoisted(() => ({
  deleteAccount: vi.fn(),
  getDeletionStats: vi.fn(),
  logout: vi.fn(),
}));

vi.mock('../api/client', () => ({
  authAPI: { deleteAccount: mocks.deleteAccount, getDeletionStats: mocks.getDeletionStats },
}));
vi.mock('../contexts/AuthContext', () => ({
  useAuth: () => ({ user: { id: 1, has_password: true }, logout: mocks.logout }),
}));
vi.mock('react-i18next', async (importOriginal) => ({
  ...(await importOriginal<typeof import('react-i18next')>()),
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }),
}));
vi.mock('./Toast', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

function openForm() {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter><DeleteAccountModal isOpen onClose={vi.fn()} /></MemoryRouter>
    </QueryClientProvider>,
  );
  fireEvent.change(screen.getByPlaceholderText('deleteAccount.passwordPlaceholder'), { target: { value: 'secret' } });
  const word = screen.getByPlaceholderText('deleteAccount.confirmWord');
  fireEvent.change(word, { target: { value: 'deleteAccount.confirmWord' } });
  return word.closest('form')!;
}

describe('deleting the account', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.getDeletionStats.mockResolvedValue(null);
    mocks.deleteAccount.mockResolvedValue(undefined);
  });

  // Reviews cannot be brought back, so they go only when the person asked for it.
  it('keeps the reviews unless the person ticked them', async () => {
    fireEvent.submit(openForm());

    await waitFor(() => expect(mocks.deleteAccount).toHaveBeenCalledWith({
      delete_reviews: false, release_brand_representation: false, password_confirm: 'secret',
    }));
    await waitFor(() => expect(mocks.logout).toHaveBeenCalled());
  });

  it('removes the reviews when the person ticked them', async () => {
    const form = openForm();
    fireEvent.click(screen.getByRole('checkbox', { name: /deleteAccount.deleteReviews/ }));
    fireEvent.submit(form);

    await waitFor(() => expect(mocks.deleteAccount).toHaveBeenCalledWith(
      expect.objectContaining({ delete_reviews: true }),
    ));
  });
});
