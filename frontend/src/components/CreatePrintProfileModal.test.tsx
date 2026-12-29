import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { PrintProfile } from '../types/api';
import { CreatePrintProfileModal } from './CreatePrintProfileModal';
import {
  buildStructuredAdvancedSettings,
  buildStructuredAdvancedValues,
  dropEditedLegacyOrcaKeys,
} from './createPrintProfileOrcaFields';

const mocks = vi.hoisted(() => ({
  update: vi.fn(),
  t: (key: string) => key,
}));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: mocks.t, i18n: { exists: () => false } }) }));
vi.mock('../contexts/AuthContext', () => ({ useAuth: () => ({ user: { id: 1 } }) }));
vi.mock('../api/client', () => ({
  filamentsAPI: { list: async () => ({ items: [] }) },
  printerProfilesAPI: { listAllOwned: async () => [] },
  printProfilesAPI: { update: (...args: unknown[]) => mocks.update(...args) },
}));

const source = {
  compatible_printers: ['Exact printer configuration'],
  wipe_inward: [false],
  wipe_inward_distance: '50.000%',
  unsupported_wall_last: 'nil',
  detect_overhang_wall: '0',
  toolchange_ordering: 'default',
  toolchange_cyclic_order: '3, 2,1,4',
  toolchange_cyclic_first_layer: 0,
  enable_prime_tower: '1',
  wipe_tower_no_sparse_layers: '1',
  wipe_tower_sparse_layers_combination: ['1'],
  future_process_option: { levels: [1, 3], note: null },
};

function renderModal(settings: PrintProfile['orcaslicer_settings'] = source) {
  const profile: PrintProfile = {
    id: 42, name: 'Round trip', slug: 'round-trip', source: 'user',
    compatible_printers: ['Exact printer configuration'], orcaslicer_settings: settings,
    owner_user_id: 1, description: null, category: null, is_official: false,
    active: true, vendor: null, external_id: null, setting_id: null,
    quality_tier: null, default_nozzle: null, layer_height_mm: null,
    compatible_filaments: null, extra_metadata: null, notes: null,
    printer_links: [], filament_links: [],
    created_at: '2026-09-29T00:00:00Z', updated_at: '2026-09-29T00:00:00Z',
  };
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const modal = (currentProfile: PrintProfile, isOpen = true) => (
    <QueryClientProvider client={queryClient}>
      <CreatePrintProfileModal isOpen={isOpen} onClose={() => {}} profile={currentProfile} />
    </QueryClientProvider>
  );
  const view = render(modal(profile));
  return {
    ...view,
    rerenderModal: (nextProfile: Partial<PrintProfile>, isOpen = true) =>
      view.rerender(modal({ ...profile, ...nextProfile }, isOpen)),
  };
}

describe('structured process field round trip', () => {
  beforeEach(() => { vi.clearAllMocks(); mocks.update.mockResolvedValue({}); });

  it('retains native, vector, sentinel and precise strings until an actual edit', () => {
    const values = buildStructuredAdvancedValues(source);
    const settings = buildStructuredAdvancedSettings(values, source);
    for (const key of ['wipe_inward', 'wipe_inward_distance', 'unsupported_wall_last', 'toolchange_cyclic_order', 'toolchange_cyclic_first_layer', 'wipe_tower_sparse_layers_combination']) {
      expect(settings[key]).toEqual(source[key as keyof typeof source]);
    }
    const edited = buildStructuredAdvancedSettings({ ...values, wipe_inward_distance: '0.25' }, source);
    expect(edited.wipe_inward_distance).toBe('0.25');
    expect(source.wipe_inward_distance).toBe('50.000%');
    const cleared = buildStructuredAdvancedSettings({ ...values, toolchange_cyclic_order: '' }, source);
    expect(cleared).toHaveProperty('toolchange_cyclic_order', '');
    expect(buildStructuredAdvancedSettings(buildStructuredAdvancedValues({}), {})).toEqual({});
  });

  it('reads Orca nightly names of adaptive infill and drops them only after an edit', () => {
    const nightly = { tpms_adaptive: 'smooth_blend', tpms_interior_density: '12%', adaptive_infill_gradient: 'linear' };
    const values = buildStructuredAdvancedValues(nightly);
    expect(values).toMatchObject({ adaptive_infill_mode: 'smooth_blend', adaptive_infill_interior_density: '12', adaptive_infill_gradient: 'linear' });

    const untouched: Record<string, unknown> = { ...nightly, ...buildStructuredAdvancedSettings(values, nightly) };
    dropEditedLegacyOrcaKeys(untouched, values, nightly);
    expect(untouched).toEqual(nightly);

    const editedValues = { ...values, adaptive_infill_mode: 'lobes' };
    const edited: Record<string, unknown> = { ...nightly, ...buildStructuredAdvancedSettings(editedValues, nightly) };
    dropEditedLegacyOrcaKeys(edited, editedValues, nightly);
    expect(edited).toEqual({ adaptive_infill_mode: 'lobes', tpms_interior_density: '12%', adaptive_infill_gradient: 'linear' });
  });

  it('keeps edits on refetch with empty settings and initializes again on reopen', async () => {
    const { rerenderModal } = renderModal({});
    const name = await screen.findByPlaceholderText('createPrintProfile.namePlaceholder');
    fireEvent.change(name, { target: { value: 'Typed name' } });

    rerenderModal({ name: 'Refetched name', orcaslicer_settings: {} });
    expect(screen.getByPlaceholderText('createPrintProfile.namePlaceholder')).toHaveValue('Typed name');

    rerenderModal({}, false);
    rerenderModal({ name: 'Refetched name', orcaslicer_settings: {} });
    expect(await screen.findByPlaceholderText('createPrintProfile.namePlaceholder')).toHaveValue('Refetched name');
  }, 20_000);

  it('disables dependencies, reenables on change and saves hidden original values', async () => {
    renderModal();
    const distance = await screen.findByRole('textbox', { name: 'createPrintProfile.fieldLabels.wipe_inward_distance' });
    expect(distance).toBeDisabled();
    const inward = screen.getByRole('combobox', { name: 'createPrintProfile.fieldLabels.wipe_inward' });
    fireEvent.change(inward, { target: { value: '1' } });
    expect(distance).not.toBeDisabled();
    fireEvent.change(inward, { target: { value: '0' } });
    fireEvent.click(screen.getByRole('button', { name: 'createPrintProfile.tabs.multimaterial' }));
    expect(screen.getByRole('textbox', { name: 'createPrintProfile.fieldLabels.toolchange_cyclic_order' })).toBeDisabled();
    expect(screen.getByRole('combobox', { name: 'createPrintProfile.fieldLabels.wipe_tower_sparse_layers_combination' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'createPrintProfile.saveChanges' }));
    await waitFor(() => expect(mocks.update).toHaveBeenCalledOnce());
    const saved = mocks.update.mock.calls[0][1].orcaslicer_settings;
    for (const [key, value] of Object.entries(source)) expect(saved[key]).toEqual(value);
  }, 20_000);
});
