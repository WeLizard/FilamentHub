import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { FilamentMergeModal } from './FilamentMergeModal';
import type { MergeFilamentSummary } from '../types/api';
import { mergeDraft, nameColorIssue, nameWithoutColor, recommendedKeep } from '../utils/filamentMergeHints';

const mocks = vi.hoisted(() => ({ getMergeCandidates: vi.fn(), merge: vi.fn() }));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, options?: Record<string, unknown>) => options
      ? `${key} ${Object.values(options).join(' ')}`
      : key,
  }),
}));
vi.mock('../api/client', () => ({ filamentsAPI: mocks }));
vi.mock('./Toast', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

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

function mount(pair: { filament: MergeFilamentSummary; candidate: MergeFilamentSummary } = { filament: newer, candidate: older }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <FilamentMergeModal
        filament={newer}
        reviewPair={pair}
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
    const newerChoice = await screen.findByRole('radio', { name: /#520/ });
    const olderChoice = screen.getByRole('radio', { name: /#519/ });
    expect(olderChoice).toBeChecked();

    fireEvent.click(newerChoice);
    await waitFor(() => expect(mocks.getMergeCandidates).toHaveBeenLastCalledWith(519, 520));
    fireEvent.click(screen.getByRole('button', { name: 'catalogMerge.merge' }));
    await waitFor(() => expect(mocks.merge).toHaveBeenCalledWith(519, 520, expect.anything()));
  });

  it('saves the corrected name and colour on the card that stays', async () => {
    mount();
    await screen.findByRole('radio', { name: /#519/ });
    fireEvent.change(await screen.findByLabelText('catalogMerge.fixName'), { target: { value: ' PLA Basic ' } });
    fireEvent.change(screen.getByLabelText('catalogMerge.fixColor'), { target: { value: 'Jade' } });
    const merge = screen.getByRole('button', { name: 'catalogMerge.merge' });
    await waitFor(() => expect(merge).toBeEnabled());
    fireEvent.click(merge);
    await waitFor(() => expect(mocks.merge).toHaveBeenCalledWith(520, 519, {
      name: 'PLA Basic', color_name: 'Jade', color_hex: '#fffefa',
    }));
  });

  it('carries the colour over when the card that stays has none', async () => {
    const noColour = { ...older, color_name: null, color_hex: null };
    mocks.getMergeCandidates.mockImplementation(async (sourceId: number) => ({
      source: sourceId === newer.id ? newer : noColour,
      candidates: [{ ...(sourceId === newer.id ? noColour : newer), likely_same: true }],
    }));
    mocks.merge.mockResolvedValue(noColour);
    mount({ filament: newer, candidate: noColour });
    expect(await screen.findByLabelText('catalogMerge.fixColorHex')).toHaveValue('#f8f8f0');
    const merge = screen.getByRole('button', { name: 'catalogMerge.merge' });
    await waitFor(() => expect(merge).toBeEnabled());
    fireEvent.click(merge);
    await waitFor(() => expect(mocks.merge).toHaveBeenCalledWith(520, 519, {
      name: 'PLA Basic PLA', color_name: 'Jade White', color_hex: '#f8f8f0',
    }));
  });

  it('sends a colour the admin erased as empty', async () => {
    mount();
    fireEvent.change(await screen.findByLabelText('catalogMerge.fixColorHex'), { target: { value: '' } });
    const merge = screen.getByRole('button', { name: 'catalogMerge.merge' });
    await waitFor(() => expect(merge).toBeEnabled());
    fireEvent.click(merge);
    await waitFor(() => expect(mocks.merge).toHaveBeenCalledWith(520, 519, expect.objectContaining({ color_hex: null })));
  });

  it('uses the default reviewed survivor for the original merge direction', async () => {
    mount();
    await screen.findByRole('radio', { name: /#519/ });
    const merge = screen.getByRole('button', { name: 'catalogMerge.merge' });
    await waitFor(() => expect(merge).toBeEnabled());
    fireEvent.click(merge);
    await waitFor(() => expect(mocks.merge).toHaveBeenCalledWith(520, 519, expect.anything()));
  });
});

describe('merge suggestions', () => {
  it('suggests keeping the card more people already use, the older one on a tie', () => {
    expect(recommendedKeep({ filament: { ...newer, spools: 5 }, candidate: older })).toEqual({ id: newer.id, reason: 'moreData' });
    expect(recommendedKeep({ filament: { ...newer, spools: 1 }, candidate: older })).toEqual({ id: older.id, reason: 'moreData' });
    expect(recommendedKeep({ filament: { ...newer, spools: 3 }, candidate: older })).toEqual({ id: older.id, reason: 'older' });
  });

  it('cuts the colour out of a name without eating the rest of it', () => {
    expect(nameWithoutColor('PLA Basic (Jade White)', 'Jade White')).toBe('PLA Basic');
    expect(nameWithoutColor('PLA Basic - jade white', 'Jade White')).toBe('PLA Basic');
    expect(nameWithoutColor('Jade White', 'Jade White')).toBe('Jade White');
    expect(nameWithoutColor('Silk+ Red', 'Red')).toBe('Silk+');
    expect(nameWithoutColor('Reddish PLA', 'Red')).toBe('Reddish PLA');
    expect(nameWithoutColor('Bored', 'Red')).toBe('Bored');
  });

  it('flags names that repeat or contain the colour', () => {
    expect(nameColorIssue({ name: 'Red', color_name: 'red' })).toBe('sameAsColor');
    expect(nameColorIssue({ name: 'PLA (Red)', color_name: 'Red' })).toBe('colorInName');
    expect(nameColorIssue({ name: 'PLA Basic', color_name: 'Red' })).toBeNull();
    expect(nameColorIssue({ name: 'Reddish PLA', color_name: 'Red' })).toBeNull();
  });
});

describe('merge draft', () => {
  it('keeps the colour of the card that stays and fills only what it lacks', () => {
    expect(mergeDraft(older, newer)).toMatchObject({ colorName: 'Jade White', colorHex: '#fffefa', borrowed: {} });
    expect(mergeDraft({ ...older, color_hex: null }, newer)).toMatchObject({
      colorHex: '#f8f8f0',
      borrowed: { colorHex: newer.id },
    });
  });

  it('never gives a named colour the HEX of a different one', () => {
    const red = { ...older, color_name: 'Red', color_hex: null };
    expect(mergeDraft(red, { ...newer, color_name: 'Blue', color_hex: '#0000ff' }).colorHex).toBe('');
    expect(mergeDraft(red, { ...newer, color_name: null, color_hex: '#0000ff' }).colorHex).toBe('');
  });
});
