import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { WorkshopOverview } from '../../api/client';
import { WorkshopPanel } from './WorkshopPanel';

const api = vi.hoisted(() => ({
  overview: vi.fn(),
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
};

function inside(role: 'admin' | 'member'): WorkshopOverview {
  return {
    ...outside,
    workshop: {
      id: 1,
      my_role: role,
      members: [
        { id: 1, user_id: 1, name: 'owner', role: 'admin', is_me: role === 'admin', joined_at: '' },
        { id: 2, user_id: 2, name: 'member', role: 'member', is_me: role === 'member', joined_at: '' },
      ],
      invites: [],
      limits: { members: 4 },
    },
  };
}

describe('WorkshopPanel', () => {
  beforeEach(() => {
    Object.values(api).forEach((mock) => mock.mockReset());
  });

  it('shows nothing to a person the trial does not concern, so the waitlist card stands alone', async () => {
    api.overview.mockResolvedValue(outside);
    const { container } = show();

    await waitFor(() => expect(api.overview).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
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

  // Owner decision 2026-12-09: the tab holds the people only; printers and
  // spools are common and live in their own lists, with no sharing switches.
  it('shows the people and no printers, shelf or sharing switches', async () => {
    api.overview.mockResolvedValue(inside('member'));
    show();

    expect(await screen.findByText('owner')).toBeInTheDocument();
    expect(screen.getByText('member')).toBeInTheDocument();
    expect(screen.queryByRole('switch')).not.toBeInTheDocument();
    // A member who is not an administrator is offered no invitation form.
    expect(screen.queryByRole('button', { name: 'workshop.invite.send' })).not.toBeInTheDocument();
  });

  it('offers an administrator the invitation form', async () => {
    api.overview.mockResolvedValue(inside('admin'));
    show();

    expect(await screen.findByRole('button', { name: 'workshop.invite.send' })).toBeInTheDocument();
  });
});
