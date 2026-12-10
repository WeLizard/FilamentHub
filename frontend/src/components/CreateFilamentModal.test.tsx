import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { CreateFilamentModal } from './CreateFilamentModal';
import type { Filament } from '../types/api';

const mocks = vi.hoisted(() => ({ create: vi.fn(), update: vi.fn(), role: 'user' }));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }),
}));
vi.mock('../contexts/AuthContext', () => ({
  useAuth: () => ({ user: { id: 7, role: mocks.role, brand_id: 5, active_organization_id: null } }),
}));
vi.mock('../api/client', () => ({
  filamentsAPI: {
    create: mocks.create,
    update: mocks.update,
    getMaterialTypes: vi.fn().mockResolvedValue(['PLA']),
    getMaterialTypeGroups: vi.fn().mockResolvedValue([]),
    getTypicalMaterialValues: vi.fn().mockResolvedValue({ material_type: 'PLA', density: 1.24, density_group: 'PLA' }),
    countryCells: vi.fn().mockResolvedValue([]),
  },
  brandsAPI: {
    myTerritories: vi.fn().mockResolvedValue({ is_admin: false, can_edit_filament_common: false, territories: [] }),
    countryCells: vi.fn().mockResolvedValue([]),
    list: vi.fn().mockResolvedValue({ items: [{ id: 5, verified: true, currency: 'USD' }] }),
  },
  filamentLinesAPI: { list: vi.fn().mockResolvedValue([]), create: vi.fn() },
  qrAPI: { getQRCodeURL: vi.fn(), downloadQRCode: vi.fn() },
}));

const blackPla: Filament = {
  id: 902,
  brand_id: 5,
  brand_name: 'Example',
  name: 'Black PLA',
  material_type: 'PLA',
  color_name: 'Black',
  color_hex: '#FFFFFF',
  color_group: 'black',
  color_group_source: 'auto',
  ral_code: null,
  visual_settings: null,
  diameter: 1.75,
  density: 1.24,
  price_per_kg: null,
  spool_weight: null,
  empty_spool_weight_g: null,
  recommended_nozzle_temp_min: null,
  recommended_nozzle_temp_max: null,
  recommended_bed_temp_min: null,
  recommended_bed_temp_max: null,
  required_nozzle_hrc: null,
  description: null,
  views_count: 0,
  scans_count: 0,
  qr_code: null,
  active: true,
  availability: 'available',
  packagings: [],
  additives: [],
  property_claims: [],
  bed_adhesives: [],
  post_processing_chemicals: [],
  created_at: '2026-11-29T10:00:00Z',
  updated_at: '2026-11-29T10:00:00Z',
};

function mount(filament?: Parameters<typeof CreateFilamentModal>[0]['filament']) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <CreateFilamentModal isOpen onClose={vi.fn()} brandId={5} filament={filament} />
    </QueryClientProvider>,
  );
}

function fillRequiredFields() {
  fireEvent.change(screen.getByPlaceholderText('createFilament.namePlaceholder'), { target: { value: 'Black PLA' } });
  fireEvent.change(screen.getByPlaceholderText('createFilament.selectOrEnterMaterial'), { target: { value: 'PLA' } });
}

describe('CreateFilamentModal HEX handling', () => {
  beforeEach(() => {
    mocks.create.mockReset().mockResolvedValue({ id: 903, qr_code: null });
    mocks.update.mockReset().mockResolvedValue({ id: 902 });
    mocks.role = 'user';
  });

  it.each(['000000', '#000000'])('normalizes %s before showing it in the picker and creating the material', async (input) => {
    mount();
    fillRequiredFields();
    const hex = screen.getByLabelText('colorMaterial.hexColor');
    fireEvent.change(hex, { target: { value: input } });

    expect(hex).toHaveValue('#000000');
    expect(hex).toHaveAttribute('aria-invalid', 'false');
    fireEvent.click(screen.getByRole('button', { name: 'createFilament.create' }));

    await waitFor(() => expect(mocks.create).toHaveBeenCalledWith(expect.objectContaining({ color_hex: '#000000' })));
    const footer = screen.getByTestId('filament-save-footer');
    expect(footer).toHaveClass('shrink-0');
    expect(footer.previousElementSibling).toHaveClass('overflow-y-auto');
    expect(within(footer).getByRole('status')).toHaveTextContent('createFilament.createSuccess');
  });

  it('blocks invalid HEX and keeps the field error beside Save outside the scroller', async () => {
    mount();
    fillRequiredFields();
    fireEvent.change(screen.getByLabelText('colorMaterial.hexColor'), { target: { value: '#GG0000' } });
    expect(screen.getByLabelText('colorMaterial.hexColor')).toHaveAttribute('aria-invalid', 'true');
    fireEvent.click(screen.getByRole('button', { name: 'createFilament.create' }));

    const footer = screen.getByTestId('filament-save-footer');
    expect(within(footer).getByRole('alert')).toHaveTextContent('createFilament.invalidColorHex');
    expect(mocks.create).not.toHaveBeenCalled();
  });

  it('normalizes the edit payload and keeps update success in the pinned footer', async () => {
    mount(blackPla);
    const hex = await screen.findByLabelText('colorMaterial.hexColor');
    fireEvent.change(hex, { target: { value: '000000' } });
    fireEvent.click(screen.getByRole('button', { name: 'createFilament.save' }));

    await waitFor(() => expect(mocks.update).toHaveBeenCalledWith(902, expect.objectContaining({ color_hex: '#000000' })));
    expect(within(screen.getByTestId('filament-save-footer')).getByRole('status')).toHaveTextContent('createFilament.updateSuccess');
  });

  // A typical density shown in an empty field once went into the catalog on an
  // unchanged save: a PEBA got 1.24 instead of about 1.0.
  it('saves a filament without a density without inventing one', async () => {
    mocks.role = 'admin';
    mount({ ...blackPla, density: null });
    const density = await screen.findByPlaceholderText('createFilament.densityTypical');
    expect(density).toHaveValue(null);
    fireEvent.click(screen.getByRole('button', { name: 'createFilament.save' }));

    await waitFor(() => expect(mocks.update).toHaveBeenCalledOnce());
    const payload = mocks.update.mock.calls[0][1];
    expect(payload).toHaveProperty('drying_required');
    expect(payload.density).toBeUndefined();
  });
});
