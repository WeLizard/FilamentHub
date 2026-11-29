import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { FilamentMergeModal } from './FilamentMergeModal';

const mocks = vi.hoisted(() => ({ getMergeCandidates: vi.fn(), merge: vi.fn() }));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, options?: Record<string, unknown>) => options
      ? `${key} ${Object.values(options).join(' ')}`
      : key,
  }),
}));
vi.mock('../api/client', () => ({ filamentsAPI: mocks }));
vi.mock('./Toast', () => ({ toast: { success: vi.fn() } }));

const newer = {
  id: 520,
  name: 'PLA Basic',
  slug: 'pla-basic',
  material_type: 'PLA',
  diameter: 1.75,
  color_name: 'Jade White',
  color_hex: '#f8f8f0',
  has_qr_code: false,
  presets: 0,
  spools: 2,
  reviews: 0,
};
const older = {
  ...newer,
  id: 519,
  name: 'PLA Basic PLA',
  slug: 'pla-basic-pla',
  color_hex: '#fffefa',
  presets: 3,
  spools: 0,
};

function mount() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <FilamentMergeModal
        filament={newer}
        reviewPair={{ filament: newer, candidate: older }}
        initialTargetId={older.id}
        onClose={vi.fn()}
      />
    </QueryClientProvider>,
  );
}

describe('reviewed filament merge direction', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.getMergeCandidates.mockImplementation(async (sourceId: number, includeId: number) => ({
      source: sourceId === newer.id ? newer : older,
      candidates: [{ ...(includeId === older.id ? older : newer), likely_same: true }],
    }));
    mocks.merge.mockResolvedValue(older);
  });

  it('offers both reviewed records as the survivor and merges into the selected one', async () => {
    mount();
    const newerChoice = await screen.findByRole('radio', { name: /#520.*catalogMerge.keepChoice/ });
    const olderChoice = screen.getByRole('radio', { name: /#519.*catalogMerge.keepChoice/ });
    expect(olderChoice).toBeChecked();

    fireEvent.click(newerChoice);
    await waitFor(() => expect(mocks.getMergeCandidates).toHaveBeenLastCalledWith(519, 520));
    fireEvent.click(screen.getByRole('button', { name: 'catalogMerge.merge' }));
    await waitFor(() => expect(mocks.merge).toHaveBeenCalledWith(519, 520));
  });

  it('uses the default reviewed survivor for the original merge direction', async () => {
    mount();
    await screen.findByRole('radio', { name: /#519.*catalogMerge.keepChoice/ });
    const merge = screen.getByRole('button', { name: 'catalogMerge.merge' });
    await waitFor(() => expect(merge).toBeEnabled());
    fireEvent.click(merge);
    await waitFor(() => expect(mocks.merge).toHaveBeenCalledWith(520, 519));
  });
});
