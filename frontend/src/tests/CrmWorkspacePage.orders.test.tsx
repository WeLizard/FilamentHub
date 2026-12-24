import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { CrmOrder } from '../types/api';
import { CrmWorkspacePage } from '../pages/CrmWorkspacePage';

const mocks = vi.hoisted(() => ({
  listOrders: vi.fn(),
  updateOrder: vi.fn(),
  replaceOrderReservations: vi.fn(),
  listSpools: vi.fn(),
}));

vi.mock('../contexts/AuthContext', () => ({
  useAuth: () => ({ user: { id: 1, currency: 'RUB' } }),
}));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }),
}));
vi.mock('../hooks/useUserCurrency', () => ({ useUserCurrency: () => ({ currency: 'RUB' }) }));
vi.mock('../api/client', () => {
  const empty = () => Promise.resolve({ items: [], total: 0, page: 1, size: 20 });
  const own = mocks as Record<string, unknown>;
  return {
    crmAPI: new Proxy({}, { get: (_target, name) => own[String(name)] ?? empty }),
    spoolsAPI: { list: mocks.listSpools },
  };
});

const order = {
  id: 7,
  quote_id: 3,
  customer_id: null,
  number: 'O-7',
  title: 'Print enclosure',
  status: 'new',
  currency: 'RUB',
  total: 1200,
  due_date: null,
  note: null,
  material_requirements: [{
    line_id: 'line-a',
    label: 'PLA black',
    filament_id: 12,
    required_base_g: 300,
    required_planned_g: 330,
    suggested_spool_ids: [41],
    suggested_allocations: [{ spool_id: 41, weight_g: 330 }],
  }],
  spool_reservations: [],
  completed_at: null,
  created_at: '2026-10-20T00:00:00Z',
  updated_at: '2026-10-20T00:00:00Z',
  customer: null,
} as CrmOrder;

function renderOrders() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter><CrmWorkspacePage activeTab="orders" /></MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('orders of the workspace', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.listOrders.mockResolvedValue({ items: [order], total: 1, page: 1, size: 20 });
    mocks.listSpools.mockResolvedValue([
      { id: 41, filament_id: 12, state: 'active', remaining_weight_g: 800, filament: { name: 'PLA black', material_type: 'PLA' } },
      { id: 42, filament_id: 12, state: 'shelf', remaining_weight_g: 1000, filament: { name: 'PLA black', material_type: 'PLA' } },
    ]);
  });

  it('moves the order to the status a person picked', async () => {
    mocks.updateOrder.mockResolvedValue({ ...order, status: 'in_production' });
    renderOrders();

    await screen.findByText('Print enclosure');
    const move = screen.getByRole('option', { name: 'crmWorkspace.status.order.in_production' }).closest('select')!;
    fireEvent.change(move, { target: { value: 'in_production' } });

    await waitFor(() => expect(mocks.updateOrder).toHaveBeenCalledWith(7, { status: 'in_production' }));
  });

  it('saves the spools and grams set aside for the order', async () => {
    mocks.replaceOrderReservations.mockResolvedValue(order);
    renderOrders();

    fireEvent.click(await screen.findByRole('button', { name: /crmWorkspace.reservations.materialPlan/ }));
    const weight = await screen.findByRole('spinbutton', { name: 'crmWorkspace.reservations.weight' });
    expect(weight).toHaveValue(330);
    fireEvent.change(weight, { target: { value: '345.5' } });
    const spool = (await screen.findAllByRole('option', { name: /PLA black · PLA · 1000 g/ }))[0].closest('select')!;
    fireEvent.change(spool, { target: { value: '42' } });
    fireEvent.click(screen.getByRole('button', { name: 'crmWorkspace.actions.save' }));

    await waitFor(() => expect(mocks.replaceOrderReservations).toHaveBeenCalledWith(7, [
      { material_line_key: 'line-a', material_label: 'PLA black', spool_id: 42, weight_g: 345.5 },
    ]));
  });
});
