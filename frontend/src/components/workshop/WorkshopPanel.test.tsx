import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { WorkshopOverview, WorkshopPrinter } from '../../api/client';
import { WorkshopPanel } from './WorkshopPanel';

const api = vi.hoisted(() => ({
  overview: vi.fn(),
  printers: vi.fn(),
  shelf: vi.fn(),
  printerSpools: vi.fn(),
  assignSlot: vi.fn(),
  acceptInvite: vi.fn(),
}));

vi.mock('../../api/client', () => ({ workshopAPI: api }));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, params?: Record<string, unknown>) =>
      params ? `${key}:${Object.values(params).join(',')}` : key,
  }),
}));

function show() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <WorkshopPanel />
    </QueryClientProvider>,
  );
}

const outside: WorkshopOverview = {
  can_create: false,
  workshop: null,
  pending_invites: [],
  my_printers: [],
};

const spool = {
  id: 5,
  user_id: 1,
  filament_id: null,
  filament: null,
  preferred_preset_id: 9,
  initial_weight_g: 1000,
  used_weight_g: 250,
  remaining_weight_g: 750,
  remaining_pct: 75,
  price: null,
  currency: null,
  state: 'shelf' as const,
  source: 'manual',
  lot_nr: null,
  comment: null,
  created_at: '',
  updated_at: '',
  last_used_at: null,
  extra: { display_name: 'Grey PETG' },
};

const sharedPrinter: WorkshopPrinter = {
  id: 3,
  name: 'Shared Voron',
  printer_id: null,
  owner_user_id: 1,
  owner_name: 'owner',
  is_mine: false,
  owner_shares_spools: true,
  last_seen_at: null,
  material_systems: [
    {
      id: 1,
      name: 'Feed',
      kind: 'direct_feed',
      provider: 'manual',
      slots: [
        {
          id: 7,
          provider_index: 0,
          label: null,
          kind: 'slot',
          assignment_revision: 2,
          preset_id: null,
          spool_id: null,
          spool: null,
        },
      ],
    },
  ],
};

describe('WorkshopPanel', () => {
  beforeEach(() => {
    Object.values(api).forEach((mock) => mock.mockReset());
    api.printers.mockResolvedValue([]);
    api.shelf.mockResolvedValue({ owners: [] });
  });

  it('shows nothing to a person the trial does not concern, so the waitlist card stands alone', async () => {
    api.overview.mockResolvedValue(outside);
    const { container } = show();

    await waitFor(() => expect(api.overview).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
    expect(api.printers).not.toHaveBeenCalled();
  });

  it('lets an invited person accept the invitation', async () => {
    api.overview.mockResolvedValue({
      ...outside,
      pending_invites: [{ id: 4, invited_by_name: 'owner', role: 'member', expires_at: '' }],
    });
    api.acceptInvite.mockResolvedValue(outside);
    show();

    fireEvent.click(await screen.findByRole('button', { name: 'workshop.invited.accept' }));

    await waitFor(() => expect(api.acceptInvite).toHaveBeenCalledWith(4));
  });

  it("puts the owner's spool into a slot of a shared printer", async () => {
    api.overview.mockResolvedValue({
      ...outside,
      workshop: {
        id: 1,
        my_role: 'member',
        my_share_spools: true,
        members: [],
        invites: [],
        shared_printer_count: 1,
        limits: { members: 4, shared_printers: 4 },
      },
    });
    api.printers.mockResolvedValue([sharedPrinter]);
    api.printerSpools.mockResolvedValue([spool]);
    api.assignSlot.mockResolvedValue(sharedPrinter);
    show();

    fireEvent.click(await screen.findByRole('button', { name: 'workshop.printers.put' }));
    fireEvent.click(await screen.findByRole('button', { name: /Grey PETG/ }));

    await waitFor(() =>
      expect(api.assignSlot).toHaveBeenCalledWith(3, sharedPrinter.material_systems[0].slots[0], spool),
    );
    // A member who is not an administrator is offered no invitation form.
    expect(screen.queryByRole('button', { name: 'workshop.invite.send' })).not.toBeInTheDocument();
  });
});
