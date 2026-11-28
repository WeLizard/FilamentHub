import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fakeEdgeKit } from '../tests/fakeEdgeKit';
import { currencySymbol } from '../utils/currency';

const apiMocks = vi.hoisted(() => ({
  assignMaterialSlot: vi.fn(),
  createSpool: vi.fn(),
  createBatch: vi.fn(),
  batchLimit: vi.fn(),
  listCurrencies: vi.fn(),
  updateSpool: vi.fn(),
  listPresets: vi.fn(),
  getFilament: vi.fn(),
  listFilaments: vi.fn(),
  colorVariants: vi.fn(),
  listPrinters: vi.fn(),
  getPrinter: vi.fn(),
  toastSuccess: vi.fn(),
  identifyTag: vi.fn(),
  linkTag: vi.fn(),
  resolveTag: vi.fn(),
  scanQr: vi.fn(),
  issueQr: vi.fn(),
  currency: 'RUB',
  pluginEmbedded: false,
}));
const station = vi.hoisted(() => ({ kit: null as null | ReturnType<typeof import('../tests/fakeEdgeKit').fakeEdgeKit> }));

vi.mock('../utils/edgeTagStation', async (importOriginal) => {
  const original = await importOriginal<typeof import('../utils/edgeTagStation')>();
  return {
    ...original,
    connectEdgeTagStation: () => original.EdgeTagStation.connect(station.kit!.open),
  };
});

vi.mock('react-i18next', async (importOriginal) => ({
  ...(await importOriginal<typeof import('react-i18next')>()),
  useTranslation: () => ({
    t: (key: string, values?: Record<string, unknown>) => key.startsWith('profilePage.spoolAddModal.preview')
      ? `${key} ${JSON.stringify(values)}`
      : key,
    i18n: { language: 'en' },
  }),
}));

vi.mock('../contexts/AuthContext', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../contexts/AuthContext')>()),
  useAuth: () => ({ user: { id: 1 } }),
}));

vi.mock('../hooks/useUserCurrency', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../hooks/useUserCurrency')>()),
  useUserCurrency: () => ({ currency: apiMocks.currency }),
}));

vi.mock('../api/client', async (importOriginal) => {
  const original = await importOriginal<typeof import('../api/client')>();
  return {
    ...original,
    currenciesAPI: { list: apiMocks.listCurrencies },
    physicalPrintersAPI: {
      ...original.physicalPrintersAPI,
      list: apiMocks.listPrinters,
      get: apiMocks.getPrinter,
    },
    filamentsAPI: {
      ...original.filamentsAPI,
      get: apiMocks.getFilament,
      list: apiMocks.listFilaments,
      colorVariants: apiMocks.colorVariants,
    },
    spoolTagsAPI: {
      ...original.spoolTagsAPI,
      identify: apiMocks.identifyTag,
      link: apiMocks.linkTag,
      resolve: apiMocks.resolveTag,
    },
    qrAPI: {
      ...original.qrAPI,
      scan: apiMocks.scanQr,
    },
    spoolQrAPI: {
      ...original.spoolQrAPI,
      issue: apiMocks.issueQr,
    },
    presetsAPI: {
      ...original.presetsAPI,
      list: apiMocks.listPresets,
    },
    spoolsAPI: {
      ...original.spoolsAPI,
      create: apiMocks.createSpool,
      createBatch: apiMocks.createBatch,
      batchLimit: apiMocks.batchLimit,
      update: apiMocks.updateSpool,
    },
  };
});

vi.mock('../components/presetSlots/assignmentDelivery', async (importOriginal) => ({
  ...(await importOriginal<
    typeof import('../components/presetSlots/assignmentDelivery')
  >()),
  assignMaterialSlot: apiMocks.assignMaterialSlot,
  assignmentDeliveryNotice: () => ({
    tone: 'success',
    key: 'presetSlots.delivery.delivered',
  }),
}));

vi.mock('../components/Toast', () => ({
  toast: {
    error: vi.fn(),
    info: vi.fn(),
    success: apiMocks.toastSuccess,
    warning: vi.fn(),
  },
}));

vi.mock('../utils/pluginBridge', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../utils/pluginBridge')>()),
  isPluginEmbed: () => apiMocks.pluginEmbedded,
}));

import { SpoolCard, SpoolForm } from './ProfilePage';

describe('SpoolForm printer placement', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    apiMocks.currency = 'RUB';
    apiMocks.pluginEmbedded = false;
    apiMocks.listCurrencies.mockResolvedValue([
      { code: 'RUB', symbol: '₽', decimals: 2, rounding_step: 10, countries: ['RU'] },
      { code: 'EUR', symbol: '€', decimals: 2, rounding_step: 1, countries: ['DE'] },
      { code: 'IRR', symbol: '﷼', decimals: 2, rounding_step: 50000, countries: ['IR'] },
      { code: 'JPY', symbol: '¥', decimals: 0, rounding_step: 50, countries: ['JP'] },
    ]);
    apiMocks.batchLimit.mockResolvedValue({ limit: 100 });
    apiMocks.createBatch.mockResolvedValue({});
    apiMocks.listPresets.mockResolvedValue({ items: [] });
    apiMocks.listFilaments.mockResolvedValue({ items: [] });
    apiMocks.getFilament.mockResolvedValue({ id: 91, name: 'Stock PLA', active: true });
    apiMocks.colorVariants.mockResolvedValue([]);
    apiMocks.listPrinters.mockResolvedValue([
      {
        id: 948,
        logical_id: 'printer-948',
        printer_id: null,
        name: 'Bambu Lab P1S',
        printer_profile_ids: [],
        material_systems: [
          {
            id: 119,
            name: 'AMS 1',
            kind: 'ams',
            provider: 'bambu',
            capabilities: ['read', 'write'],
            active: true,
            declared_slot_count: 4,
            slots: [
              {
                id: 5757,
                provider_index: 0,
                label: 'AMS 1 · 1',
                kind: 'gate',
                active: true,
                assignment_revision: 0,
                assignment: null,
                legacy_projection: null,
              },
              {
                id: 5760,
                provider_index: 3,
                label: 'AMS 1 · 4',
                kind: 'gate',
                active: true,
                assignment_revision: 7,
                assignment: null,
                legacy_projection: null,
              },
            ],
          },
        ],
        connectors: [],
        has_api_key: false,
        printer_hostname: null,
        reports_feed: true,
        last_seen_at: null,
        created_at: '2026-09-05T12:00:00Z',
        updated_at: '2026-09-05T12:00:00Z',
      },
    ]);
    apiMocks.createSpool.mockResolvedValue({
      id: 1270,
      user_id: 1,
      filament_id: null,
      filament: null,
      initial_weight_g: 1000,
      used_weight_g: 0,
      remaining_weight_g: 1000,
      remaining_pct: 100,
      price: null,
      currency: null,
      state: 'shelf',
      source: 'manual',
      lot_nr: null,
      comment: null,
      created_at: '2026-09-05T12:00:00Z',
      updated_at: '2026-09-05T12:00:00Z',
      last_used_at: null,
      extra: null,
    });
    apiMocks.updateSpool.mockResolvedValue({});
    apiMocks.assignMaterialSlot.mockResolvedValue({ status: 'delivered' });
  });

  it('shows the canonical Bambu label and assigns its exact material slot', async () => {
    const renderForm = () => {
      const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
      });
      return render(
        <QueryClientProvider client={queryClient}>
          <SpoolForm
            mode="create"
            initialFilamentId={91}
            initialPlacement="printer"
            onSaved={vi.fn()}
            onCancel={vi.fn()}
          />
        </QueryClientProvider>,
      );
    };

    const firstRun = renderForm();

    await screen.findByText('Stock PLA');
    expect(apiMocks.listPrinters).toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', {
      name: 'profilePage.spoolAddModal.submit',
    }));

    const fourthAmsSlot = await screen.findByRole('button', { name: 'AMS 1 · 4' });
    expect(screen.queryByRole('button', { name: '3' })).not.toBeInTheDocument();
    fireEvent.click(fourthAmsSlot);
    fireEvent.click(screen.getByRole('button', {
      name: 'profilePage.spoolGateStep.assign',
    }));

    await waitFor(() => {
      expect(apiMocks.assignMaterialSlot).toHaveBeenCalledWith(948, 119, 5760, {
        expected_revision: 7,
        expected_spool_id: null,
        spool_id: 1270,
      });
    });
    await waitFor(() => expect(apiMocks.toastSuccess).toHaveBeenCalledTimes(1));
    firstRun.unmount();

    renderForm();
    await screen.findByText('Stock PLA');
    fireEvent.click(await screen.findByRole('button', {
      name: 'profilePage.spoolAddModal.submit',
    }));
    fireEvent.click(await screen.findByRole('button', { name: 'AMS 1 · 4' }));
    fireEvent.click(screen.getByRole('button', {
      name: 'profilePage.spoolGateStep.assign',
    }));
    await waitFor(() => expect(apiMocks.assignMaterialSlot).toHaveBeenCalledTimes(2));
    expect(apiMocks.toastSuccess).toHaveBeenCalledTimes(2);
    expect(apiMocks.toastSuccess).toHaveBeenLastCalledWith(
      'presetSlots.delivery.delivered',
      undefined,
      'preset-slot-assignment-delivery',
    );
  });

  it('edits only changed fields and guards an intentional weight edit', async () => {
    const spool = {
      id: 1270,
      user_id: 1,
      filament_id: 44,
      filament: null,
      initial_weight_g: 1000,
      used_weight_g: 5,
      remaining_weight_g: 995,
      remaining_pct: 99.5,
      price: 20,
      currency: 'RUB',
      state: 'active' as const,
      source: 'manual',
      lot_nr: 'LOT-1',
      comment: 'old comment',
      created_at: '2026-09-05T12:00:00Z',
      updated_at: '2026-09-05T12:00:00Z',
      last_used_at: null,
      extra: null,
    };

    const view = render(
      <QueryClientProvider client={new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
      })}>
        <SpoolForm mode="edit" spool={spool} onSaved={vi.fn()} onCancel={vi.fn()} />
      </QueryClientProvider>,
    );

    fireEvent.change(screen.getByDisplayValue('old comment'), {
      target: { value: 'new comment' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'profilePage.spoolEditModal.submit' }));

    await waitFor(() => expect(apiMocks.updateSpool).toHaveBeenCalledWith(1270, {
      comment: 'new comment',
    }));

    view.rerender(
      <QueryClientProvider client={new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
      })}>
        <SpoolForm
          mode="edit"
          spool={{ ...spool, comment: 'new comment' }}
          onSaved={vi.fn()}
          onCancel={vi.fn()}
        />
      </QueryClientProvider>,
    );
    fireEvent.change(screen.getByDisplayValue('1000'), { target: { value: '900' } });
    fireEvent.click(screen.getByRole('button', { name: 'profilePage.spoolEditModal.submit' }));

    // A label-weight edit is not a balance check: the used amount stays out of it.
    await waitFor(() => expect(apiMocks.updateSpool).toHaveBeenLastCalledWith(1270, {
      initial_weight_g: 900,
      expected_initial_weight_g: 1000,
    }));

    view.unmount();
    render(
      <QueryClientProvider client={new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
      })}>
        <SpoolForm mode="edit" spool={spool} onSaved={vi.fn()} onCancel={vi.fn()} />
      </QueryClientProvider>,
    );
    fireEvent.change(screen.getByDisplayValue('5'), { target: { value: '8' } });
    fireEvent.click(screen.getByRole('button', { name: 'profilePage.spoolEditModal.submit' }));

    await waitFor(() => expect(apiMocks.updateSpool).toHaveBeenLastCalledWith(1270, {
      used_weight_g: 8,
      expected_initial_weight_g: 1000,
      expected_used_weight_g: 5,
    }));
  });

  it.each([
    { currency: 'RUB', price: '12.34', step: '0.01', totalShares: '4.12 ₽ × 1, 4.11 ₽ × 2' },
    { currency: 'EUR', price: '12.34', step: '0.01', totalShares: '4.12 € × 1, 4.11 € × 2' },
    { currency: 'IRR', price: '12.34', step: '0.01', totalShares: '4.12 ﷼ × 1, 4.11 ﷼ × 2' },
    { currency: 'JPY', price: '12.34', step: '1', totalShares: null },
    { currency: 'KWD', price: '12.345', step: 'any', totalShares: null },
    { currency: 'RUB', price: '12.3456', step: '0.01', totalShares: null },
  ])('preserves $currency $price in single/edit/per-spool and validates total currency precision', async ({ currency, price, step, totalShares }) => {
    apiMocks.currency = currency;
    const saved = {
      ...await apiMocks.createSpool(),
      price: 10,
      currency,
    };
    apiMocks.createSpool.mockClear();

    for (const flow of ['create', 'edit', 'per_spool', 'total'] as const) {
      apiMocks.createBatch.mockClear();
      const mode = flow === 'edit' ? 'edit' : 'create';
      const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      const view = render(
        <QueryClientProvider client={queryClient}>
          <SpoolForm mode={mode} spool={mode === 'edit' ? saved : undefined}
            initialFilamentId={mode === 'create' ? 91 : undefined}
            initialPlacement="shelf" onSaved={vi.fn()} onCancel={vi.fn()} />
        </QueryClientProvider>,
      );
      if (mode === 'create') await screen.findByText('Stock PLA');
      if (flow === 'per_spool' || flow === 'total') {
        fireEvent.change(view.container.querySelector('input[max]')!, { target: { value: '3' } });
        fireEvent.click(screen.getByRole('button', {
          name: `profilePage.spoolAddModal.${flow === 'total' ? 'priceTotal' : 'pricePerSpool'}`,
        }));
      }
      const input = screen.getByPlaceholderText('profilePage.spoolAddModal.pricePlaceholder') as HTMLInputElement;
      fireEvent.change(input, { target: { value: price } });
      if (flow === 'per_spool') {
        const preview = screen.getByText(/profilePage.spoolAddModal.previewPerSpool/);
        expect(preview).toHaveTextContent(`"price":"${price} ${currencySymbol(currency)}"`);
        const total = (Number(price) * 3).toFixed(4).replace(/0+$/, '');
        expect(preview).toHaveTextContent(`"total":"${total} ${currencySymbol(currency)}"`);
      }
      if (flow === 'total') {
        await waitFor(() => expect(queryClient.getQueryData(['currencies'])).toBeDefined());
        await waitFor(() => expect(input).toHaveAttribute('step', step));
        if (totalShares) {
          expect(screen.getByText(/profilePage.spoolAddModal.previewTotal/)).toHaveTextContent(totalShares);
        }
      }
      if (flow === 'total' && step === 'any') {
        expect(screen.queryByText(/apiErrors.ERR_SPOOL_BATCH_PRICE_PRECISION/)).not.toBeInTheDocument();
        expect(screen.queryByText(/profilePage.spoolAddModal.previewTotal/)).not.toBeInTheDocument();
      }
      if (flow === 'total' && step !== 'any' && !totalShares) {
        expect(input.validity.stepMismatch).toBe(true);
        expect(input.form!.checkValidity()).toBe(false);
        expect(screen.getByText(/apiErrors.ERR_SPOOL_BATCH_PRICE_PRECISION/)).toBeInTheDocument();
        expect(screen.queryByText(/profilePage.spoolAddModal.previewTotal/)).not.toBeInTheDocument();
        fireEvent.click(screen.getByRole('button', { name: 'profilePage.spoolAddModal.submit' }));
        expect(apiMocks.createBatch).not.toHaveBeenCalled();
        view.unmount();
        continue;
      }
      // A direct submit event bypasses native constraints and missed the original step=1 regression.
      expect(input.validity.stepMismatch).toBe(false);
      expect(input.form!.checkValidity()).toBe(true);
      fireEvent.click(screen.getByRole('button', { name: `profilePage.spool${mode === 'edit' ? 'Edit' : 'Add'}Modal.submit` }));

      const expected = { price: Number(price), currency };
      if (flow === 'edit') {
        await waitFor(() => expect(apiMocks.updateSpool).toHaveBeenCalledWith(saved.id, expected));
      } else if (flow === 'create') {
        await waitFor(() => expect(apiMocks.createSpool).toHaveBeenCalledWith(expect.objectContaining(expected)));
      } else {
        await waitFor(() => expect(apiMocks.createBatch).toHaveBeenCalledWith(expect.objectContaining({
          ...expected, quantity: 3, price_mode: flow,
        })));
      }
      view.unmount();
    }

    render(
      <QueryClientProvider client={new QueryClient()}>
        <SpoolCard spool={{ ...saved, price: Number(price) }} onEdit={vi.fn()}
          onUse={vi.fn()} onDelete={vi.fn()} onStateChange={vi.fn()} />
      </QueryClientProvider>,
    );
    expect(screen.getByText(`${price} ${currencySymbol(currency)}`)).toBeInTheDocument();
  });

  it.each(['', '0', '-0.01'])('keeps empty, zero and negative price constraints (%s)', async (price) => {
    const view = render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <SpoolForm mode="create" initialFilamentId={91} initialPlacement="shelf" onSaved={vi.fn()} onCancel={vi.fn()} />
      </QueryClientProvider>,
    );
    await screen.findByText('Stock PLA');
    const input = screen.getByPlaceholderText('profilePage.spoolAddModal.pricePlaceholder') as HTMLInputElement;
    fireEvent.change(input, { target: { value: price } });
    expect(input.form!.checkValidity()).toBe(price !== '-0.01');
    fireEvent.click(screen.getByRole('button', { name: 'profilePage.spoolAddModal.submit' }));
    if (price === '-0.01') {
      expect(apiMocks.createSpool).not.toHaveBeenCalled();
    } else {
      await waitFor(() => expect(apiMocks.createSpool).toHaveBeenCalledWith(expect.objectContaining({
        price: price === '' ? null : 0,
        currency: price === '' ? null : 'RUB',
      })));
    }
    view.unmount();
  });

  it('ranks the exact catalog color and diameter above a similar shelf item and requires an explicit choice', async () => {
    const catalogMaterial = {
      id: 91, name: 'Stock PLA', color_name: 'Blue', diameter: 1.75, active: true,
    };
    const shelfMaterial = { ...catalogMaterial, id: 92, diameter: 2.85 };
    apiMocks.getFilament.mockResolvedValue(shelfMaterial);
    apiMocks.listFilaments.mockImplementation(async ({ search }) => ({
      items: search ? [shelfMaterial, catalogMaterial] : [],
    }));
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const shelfSpool = {
      ...await apiMocks.createSpool(),
      filament_id: shelfMaterial.id,
    };
    apiMocks.createSpool.mockClear();
    render(
      <QueryClientProvider client={queryClient}>
        <SpoolForm mode="create" shelfSpools={[shelfSpool]} initialPlacement="shelf"
          onSaved={vi.fn()} onCancel={vi.fn()} />
      </QueryClientProvider>,
    );
    const submit = screen.getByRole('button', { name: 'profilePage.spoolAddModal.submit' });
    const picker = screen.getByRole('textbox', { name: 'profilePage.spoolAddModal.catalogLabel' });
    expect(submit).toBeDisabled();
    fireEvent.change(picker, { target: { value: 'Blue 1,750мм' } });
    const exact = await screen.findByRole('button', { name: /Stock PLA.*1\.75/ });
    const similar = screen.getByRole('button', { name: /Stock PLA.*2\.85/ });
    expect(exact.compareDocumentPosition(similar) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(exact).not.toHaveTextContent('catalogSimilar');
    expect(similar).toHaveTextContent('catalogSimilar');
    fireEvent.keyDown(picker, { key: 'Enter' });
    expect(submit).toBeDisabled();
    fireEvent.click(exact);
    fireEvent.click(submit);
    await waitFor(() => expect(apiMocks.createSpool).toHaveBeenCalledWith(expect.objectContaining({
      filament_id: 91, source: 'manual',
    })));
  });

  it('creates one spool through the idempotent batch path with the chosen preset and existing color', async () => {
    const base = {
      id: 91, brand_id: 4, brand_name: 'Maker', name: 'PLA Blue', material_type: 'PLA',
      color_name: 'Blue', color_hex: '#0000FF', line_id: 17, line_name: 'PLA', diameter: 1.75,
      active: true,
    };
    const red = { id: 92, name: 'PLA Red', color_name: 'Red', color_hex: '#FF0000' };
    const ownPreset = {
      id: 501, user_id: 1, filament_id: 91, name: 'My PLA settings', active: true,
      is_official: false, is_weighted: false,
    };
    apiMocks.listPresets.mockResolvedValue({ items: [ownPreset] });
    apiMocks.getFilament.mockImplementation(async (id: number) => id === red.id ? red : base);
    apiMocks.colorVariants.mockResolvedValue([red]);
    apiMocks.createBatch.mockResolvedValue({ spools: [{ id: 1270 }] });
    const onSaved = vi.fn();
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <SpoolForm mode="create" initialPlacement="shelf"
          onSaved={onSaved} onCancel={vi.fn()} />
      </QueryClientProvider>,
    );

    await waitFor(() => expect(apiMocks.listPresets).toHaveBeenCalledWith(expect.objectContaining({ user_id: 1 })));
    const basePreset = await screen.findByPlaceholderText('profilePage.spoolAddModal.noBasePreset');
    fireEvent.focus(basePreset);
    fireEvent.click(await screen.findByRole('button', { name: /My PLA settings/ }));
    const color = await screen.findByPlaceholderText('profilePage.spoolAddModal.spoolColor');
    fireEvent.focus(color);
    fireEvent.click(await screen.findByRole('button', { name: /Red/ }));
    const submit = screen.getByRole('button', { name: 'profilePage.spoolAddModal.submit' });
    await waitFor(() => expect(submit).toBeEnabled());
    fireEvent.click(submit);

    await waitFor(() => expect(apiMocks.createBatch).toHaveBeenCalledWith(expect.objectContaining({
      filament_id: red.id,
      base_preset_id: ownPreset.id,
      quantity: 1,
    })));
    expect(apiMocks.createSpool).not.toHaveBeenCalled();
    expect(onSaved).toHaveBeenCalledOnce();
  });

  it('keeps the base-preset and color flow available in the Orca embed form', async () => {
    apiMocks.pluginEmbedded = true;
    const base = {
      id: 91, brand_id: 4, brand_name: 'Maker', name: 'PLA Blue', material_type: 'PLA',
      color_name: 'Blue', color_hex: '#0000FF', line_id: 17, line_name: 'PLA', diameter: 1.75,
      active: true,
    };
    const ownPreset = {
      id: 501, user_id: 1, filament_id: 91, name: 'My PLA settings', active: true,
      is_official: false, is_weighted: false,
    };
    apiMocks.listPresets.mockResolvedValue({ items: [ownPreset] });
    apiMocks.getFilament.mockResolvedValue(base);
    apiMocks.createBatch.mockResolvedValue({ spools: [{ id: 1270 }] });
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <SpoolForm mode="create" initialPlacement="shelf" onSaved={vi.fn()} onCancel={vi.fn()} />
      </QueryClientProvider>,
    );

    const basePreset = await screen.findByPlaceholderText('profilePage.spoolAddModal.noBasePreset');
    fireEvent.focus(basePreset);
    fireEvent.click(await screen.findByRole('button', { name: /My PLA settings/ }));
    fireEvent.click(screen.getByRole('button', { name: 'profilePage.spoolAddModal.submit' }));

    await waitFor(() => expect(apiMocks.createBatch).toHaveBeenCalledWith(expect.objectContaining({
      filament_id: base.id,
      base_preset_id: ownPreset.id,
      quantity: 1,
    })));
  });

  it('groups the edit filament picker under alphabetical brand headings with brandless last', async () => {
    const filaments: Record<number, { brand_name: string | null; name: string }> = {
      1: { brand_name: 'Polymaker', name: 'PLA Pro' },
      2: { brand_name: 'eSUN', name: 'PETG' },
      3: { brand_name: null, name: 'Mystery PLA' },
      4: { brand_name: 'eSUN', name: 'ABS' },
    };
    apiMocks.listPresets.mockResolvedValue({
      items: Object.keys(filaments).map((id) => ({ filament_id: Number(id) })),
    });
    apiMocks.getFilament.mockImplementation(async (id: number) => ({
      id,
      color_name: null,
      ...filaments[id],
    }));
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={queryClient}>
        <SpoolForm mode="edit" onSaved={vi.fn()} onCancel={vi.fn()} />
      </QueryClientProvider>,
    );

    const picker = screen.getByPlaceholderText('profilePage.spoolAddModal.filamentPlaceholder');
    await waitFor(() => expect(apiMocks.getFilament).toHaveBeenCalledTimes(4));
    fireEvent.focus(picker);
    await screen.findByRole('button', { name: 'PETG' });

    const listText = screen.getByRole('button', { name: 'PETG' }).closest('.scrollbar-contained')!;
    expect(
      Array.from(listText.children).map((row) => row.textContent),
    ).toEqual([
      'eSUNABS',
      'PETG',
      'PolymakerPLA Pro',
      'profilePage.spoolAddModal.otherBrandMystery PLA',
    ]);
  });
});

describe('SpoolForm with an FH Edge tag station', () => {
  const UID = '04112233445566';
  const CODE = 'FHQ1_04_UExBLTE_U_abcdefghijklmnopqrstuv';

  beforeEach(() => {
    vi.clearAllMocks();
    Object.defineProperty(navigator, 'serial', { value: {}, configurable: true });
    apiMocks.listPresets.mockResolvedValue({ items: [] });
    apiMocks.listFilaments.mockResolvedValue({ items: [] });
    apiMocks.listCurrencies.mockResolvedValue([]);
    apiMocks.batchLimit.mockResolvedValue({ limit: 100 });
    apiMocks.listPrinters.mockResolvedValue([]);
    apiMocks.getFilament.mockResolvedValue({ id: 91, name: 'Stock PLA', active: true });
    apiMocks.createSpool.mockResolvedValue({ id: 1270, filament_id: 91, state: 'shelf' });
    apiMocks.identifyTag.mockImplementation(async ({ uid }: { uid: string }) => ({ uid, status: 'unlinked', spool_id: null }));
    apiMocks.linkTag.mockResolvedValue({});
    apiMocks.issueQr.mockResolvedValue({ spool_id: 1270, short_code: CODE, target_url: `https://filamenthub.ru/qr/${CODE}` });
  });

  afterEach(() => {
    Reflect.deleteProperty(navigator, 'serial');
    station.kit = null;
  });

  const renderCreateForm = (onOpenSpool?: (spoolId: number) => void) => render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <SpoolForm
        mode="create"
        initialFilamentId={91}
        initialPlacement="shelf"
        onSaved={vi.fn()}
        onCancel={vi.fn()}
        onOpenSpool={onOpenSpool}
      />
    </QueryClientProvider>,
  );

  it('links a blank tag to the spool it creates and writes the spool address on it', async () => {
    station.kit = fakeEdgeKit();
    renderCreateForm();
    await screen.findByText('Stock PLA');
    fireEvent.click(screen.getByRole('button', { name: 'edgeTags.readForNewSpool' }));
    expect(await screen.findByText('edgeTags.newBlankSpoolTag')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'profilePage.spoolAddModal.submit' }));
    await waitFor(() => expect(station.kit?.tag?.uri).toBe(`https://filamenthub.ru/qr/${CODE}`));
    expect(apiMocks.linkTag).toHaveBeenCalledWith(1270, {
      uid: UID,
      technology: 'nfc',
      format: 'ntag215',
    });
    expect(apiMocks.issueQr).toHaveBeenCalledWith(1270);
  });

  it('retries the AMS tag link on the created spool without another create or an assignment', async () => {
    const uid = 'DEADBEEF0123456789';
    const slot = {
      id: 31, active: true, kind: 'slot',
      observation: { present: true, received_at: new Date().toISOString(), tag_uid: uid, tag_match_status: 'unlinked' },
    };
    apiMocks.getPrinter.mockResolvedValue({ material_systems: [{ id: 21, provider: 'bambu', active: true, slots: [slot] }] });
    apiMocks.resolveTag.mockResolvedValue({ status: 'unlinked' });
    apiMocks.createBatch.mockResolvedValue({ spools: [{ id: 1270 }] });
    apiMocks.linkTag.mockRejectedValueOnce(new Error('link response failed')).mockResolvedValueOnce({});
    const onSaved = vi.fn();
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <SpoolForm mode="create" initialFilamentId={91} initialPlacement="shelf"
          initialSlot={{ search: 'PLA', targetKey: '11:21', slotId: 31,
            tag: { printerId: 11, materialSystemId: 21, slotId: 31, uid } }}
          onSaved={onSaved} onCancel={vi.fn()} />
      </QueryClientProvider>,
    );
    await screen.findByText('Stock PLA');
    expect(screen.queryByText('profilePage.spoolAddModal.quantity')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'profilePage.spoolAddModal.submit' }));
    await screen.findByRole('alert');
    expect(screen.getByText('spoolTags.spoolCreated')).toBeInTheDocument();
    expect(apiMocks.createBatch).toHaveBeenCalledWith(expect.objectContaining({ filament_id: 91, quantity: 1 }));
    expect(onSaved).not.toHaveBeenCalled();

    apiMocks.getPrinter.mockResolvedValueOnce({
      material_systems: [{ id: 21, provider: 'bambu', active: true,
        slots: [{ ...slot, observation: { ...slot.observation, tag_uid: 'FEED1234' } }] }],
    });
    fireEvent.click(screen.getByRole('button', { name: 'spoolTags.linkSlot' }));
    expect(await screen.findByText('spoolTags.slotChanged')).toBeInTheDocument();
    expect(apiMocks.linkTag).toHaveBeenCalledOnce();

    fireEvent.click(screen.getByRole('button', { name: 'spoolTags.linkSlot' }));
    await waitFor(() => expect(onSaved).toHaveBeenCalledOnce());
    expect(apiMocks.linkTag).toHaveBeenNthCalledWith(1, 1270, { uid, technology: 'unknown', format: undefined });
    expect(apiMocks.linkTag).toHaveBeenNthCalledWith(2, 1270, { uid, technology: 'unknown', format: undefined });
    expect(apiMocks.createBatch).toHaveBeenCalledOnce();
    expect(apiMocks.assignMaterialSlot).not.toHaveBeenCalled();
  });

  it('links a tag with another address without rewriting it', async () => {
    station.kit = fakeEdgeKit({ tag: { uid: UID, type: 'ntag215', uri: 'https://example.com/spool/7' } });
    renderCreateForm();
    await screen.findByText('Stock PLA');
    fireEvent.click(screen.getByRole('button', { name: 'edgeTags.readForNewSpool' }));
    expect(await screen.findByText('edgeTags.newSpoolTag')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'profilePage.spoolAddModal.submit' }));
    await waitFor(() => expect(apiMocks.linkTag).toHaveBeenCalled());
    expect(apiMocks.issueQr).not.toHaveBeenCalled();
    expect(station.kit.tag?.uri).toBe('https://example.com/spool/7');
  });

  it('reads the FilamentHub address on a tag like a scanned QR code', async () => {
    const code = 'FHQ1_04_UExBLTE_U_abcdefghijklmnopqrstuv';
    station.kit = fakeEdgeKit({ tag: { uid: UID, type: 'ntag213', uri: `https://filamenthub.ru/qr/${code}` } });
    apiMocks.scanQr.mockResolvedValue({ filament: null });
    renderCreateForm();
    await screen.findByText('Stock PLA');
    fireEvent.click(screen.getByRole('button', { name: 'edgeTags.readForNewSpool' }));

    await waitFor(() => expect(apiMocks.scanQr).toHaveBeenCalledWith(code));
  });

  it('starts a spool from a factory tag and keeps the factory data on it', async () => {
    apiMocks.listPresets.mockResolvedValue({ items: [{
      id: 501, user_id: 1, filament_id: 91, name: 'Other print preset', active: true,
      is_official: false, is_weighted: false,
    }] });
    station.kit = fakeEdgeKit({ tag: { uid: UID, type: 'ntag213', data: 'W/WSZA==' } });
    apiMocks.identifyTag.mockResolvedValue({
      uid: UID,
      status: 'unlinked',
      spool_id: null,
      format: 'tigertag',
      decoded: { vendor_name: 'Polymaker', material: 'PLA', color_hex: 'FF0000', initial_weight: 750 },
      filament_id: 92,
    });
    apiMocks.getFilament.mockImplementation(async (id: number) => (
      id === 92 ? { id: 92, name: 'Polymaker PLA Red', active: true } : { id: 91, name: 'Stock PLA', active: true }
    ));
    renderCreateForm();
    const presetControl = 'profilePage.spoolAddModal.noBasePreset';
    fireEvent.focus(await screen.findByPlaceholderText(presetControl));
    fireEvent.click(await screen.findByRole('button', { name: /Other print preset/ }));
    fireEvent.click(screen.getByRole('button', { name: 'edgeTags.readForNewSpool' }));

    expect(await screen.findByText('edgeTags.factoryTagMatched')).toBeInTheDocument();
    expect(apiMocks.identifyTag).toHaveBeenCalledWith({ uid: UID, chip: 'ntag213', data: 'W/WSZA==' });
    expect(await screen.findByText('Polymaker PLA Red')).toBeInTheDocument();
    expect(screen.getByDisplayValue('750')).toBeInTheDocument();
    expect(screen.queryByPlaceholderText(presetControl)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'profilePage.spoolAddModal.submit' }));
    await waitFor(() => expect(apiMocks.linkTag).toHaveBeenCalledWith(1270, {
      uid: UID,
      technology: 'nfc',
      format: 'tigertag',
    }));
    expect(apiMocks.createSpool).toHaveBeenCalledWith(expect.objectContaining({ filament_id: 92, initial_weight_g: 750 }));
    // Factory data that printers read is never written over without asking.
    expect(apiMocks.issueQr).not.toHaveBeenCalled();
    expect(station.kit.tag?.data).toBe('W/WSZA==');
  });

  it('does not take a tag that already marks a spool in the profile and offers that spool', async () => {
    station.kit = fakeEdgeKit();
    apiMocks.identifyTag.mockResolvedValue({ uid: UID, status: 'matched', spool_id: 7 });
    const onOpenSpool = vi.fn();
    renderCreateForm(onOpenSpool);
    await screen.findByText('Stock PLA');
    fireEvent.click(screen.getByRole('button', { name: 'edgeTags.readForNewSpool' }));
    expect(await screen.findByText('edgeTags.tagInUse')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'qrScanResult.openOwnSpool' }));
    expect(onOpenSpool).toHaveBeenCalledWith(7);

    fireEvent.click(screen.getByRole('button', { name: 'profilePage.spoolAddModal.submit' }));
    await waitFor(() => expect(apiMocks.createSpool).toHaveBeenCalled());
    expect(apiMocks.linkTag).not.toHaveBeenCalled();
  });
});

