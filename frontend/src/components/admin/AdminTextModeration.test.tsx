import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { TextReviewFlag } from '../../api/client';
import { AdminTextModeration } from './AdminTextModeration';

const mocks = vi.hoisted(() => ({
  listFlags: vi.fn(),
  resolveFlag: vi.fn(),
  updateFilament: vi.fn(),
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

vi.mock('../../api/client', () => ({
  textModerationAPI: {
    listFlags: (...args: unknown[]) => mocks.listFlags(...args),
    resolveFlag: (...args: unknown[]) => mocks.resolveFlag(...args),
  },
  filamentsAPI: { update: (...args: unknown[]) => mocks.updateFilament(...args) },
  brandsAPI: { update: vi.fn() },
}));

vi.mock('../Toast', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const baseFlag: TextReviewFlag = {
  id: 7,
  entity_type: 'filament',
  entity_id: 42,
  entity_label: 'Odd PLA',
  entity_url: '/filaments/42',
  can_hide: true,
  can_edit: false,
  can_clear: false,
  field_name: 'filament_name',
  text_snapshot: 'Odd PLAAAAAA',
  matched_word: null,
  language: null,
  reason: 'repeated_chars',
  status: 'open',
  author_user_id: 3,
  author_username: 'maker',
  resolved_by_user_id: null,
  resolved_at: null,
  created_at: '2026-12-20T10:00:00Z',
};

function mount(flag: TextReviewFlag) {
  mocks.listFlags.mockResolvedValue({ items: [flag], total: 1, page: 1, size: 50 });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <AdminTextModeration />
    </QueryClientProvider>,
  );
}

async function correct(text: string) {
  fireEvent.click(await screen.findByRole('button', { name: 'adminTextModeration.correct' }));
  fireEvent.change(screen.getByLabelText('adminTextModeration.correctLabel'), { target: { value: text } });
  fireEvent.click(screen.getByRole('button', { name: 'adminTextModeration.saveCorrection' }));
}

describe('text review corrections', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.resolveFlag.mockResolvedValue({});
    mocks.updateFilament.mockResolvedValue({});
  });

  it('renames a material through its own form rules, then closes the flag as kept', async () => {
    mount(baseFlag);
    await correct('Odd PLA');
    await waitFor(() => expect(mocks.resolveFlag).toHaveBeenCalledWith(7, 'keep'));
    expect(mocks.updateFilament).toHaveBeenCalledWith(42, { name: 'Odd PLA' });
  });

  it('leaves the flag open when the material refuses the new name', async () => {
    mocks.updateFilament.mockRejectedValue(new Error('taken'));
    mount(baseFlag);
    await correct('Taken PLA');
    await waitFor(() => expect(mocks.updateFilament).toHaveBeenCalled());
    expect(mocks.resolveFlag).not.toHaveBeenCalled();
  });

  it('lets the server correct an account name it owns', async () => {
    mount({ ...baseFlag, entity_type: 'user', field_name: 'full_name', can_hide: false, can_edit: true, can_clear: true });
    await correct('Banana');
    await waitFor(() => expect(mocks.resolveFlag).toHaveBeenCalledWith(7, 'edit', 'Banana'));
    expect(mocks.updateFilament).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: /adminTextModeration\.hide/ })).toBeNull();
  });
});
