import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { PrinterLimit } from '../../api/client';
import type { User } from '../../types/api';
import { AdminPrinterLimit } from '../admin/AdminPrinterLimit';
import { PrinterLimitCard, PrinterLimitNotice } from './PrinterLimit';

const api = vi.hoisted(() => ({
  printerLimit: vi.fn(),
  markPrinterLimitNoticeSeen: vi.fn(),
  joinWorkshopInterest: vi.fn(),
  adminPrinterLimit: vi.fn(),
  setAdminPrinterLimit: vi.fn(),
}));

vi.mock('../../api/client', () => ({ subscriptionAPI: api }));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, params?: Record<string, unknown>) =>
      params ? `${key}:${Object.values(params).join(',')}` : key,
  }),
}));

const over: PrinterLimit = {
  mode: 'observe',
  free_printers: 4,
  live_printers: 9,
  over_limit: true,
  notice_pending: true,
};
const person = { id: 1, subscription: null } as unknown as User;

function show(ui: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

describe('printer boundary', () => {
  beforeEach(() => {
    Object.values(api).forEach((mock) => mock.mockReset());
  });

  it('shows nothing while the boundary is switched off', async () => {
    api.printerLimit.mockResolvedValue({ ...over, mode: 'off', over_limit: false, notice_pending: false });
    const { container } = show(
      <>
        <PrinterLimitCard />
        <PrinterLimitNotice user={person} onUserUpdate={() => undefined} />
      </>,
    );

    await waitFor(() => expect(api.printerLimit).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });

  it('counts the live printers and says once that the free plan is meant for fewer', async () => {
    api.printerLimit.mockResolvedValue(over);
    api.markPrinterLimitNoticeSeen.mockResolvedValue({ ...over, notice_pending: false });
    show(
      <>
        <PrinterLimitNotice user={person} onUserUpdate={() => undefined} />
        <PrinterLimitCard />
      </>,
    );

    expect(await screen.findByText('workshop.limit.live:9')).toBeInTheDocument();
    expect(screen.getByText('workshop.limit.beyond:5')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'workshop.limit.gotIt' }));

    await waitFor(() => expect(api.markPrinterLimitNoticeSeen).toHaveBeenCalledTimes(1));
    // "Got it" is not a request for the paid plan.
    expect(api.joinWorkshopInterest).not.toHaveBeenCalled();
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: 'workshop.limit.gotIt' })).not.toBeInTheDocument(),
    );
    // The count stays: only the message is said once.
    expect(screen.getByText('workshop.limit.live:9')).toBeInTheDocument();
  });

  it('puts the person on the waitlist when they ask for the paid plan', async () => {
    api.printerLimit.mockResolvedValue(over);
    api.joinWorkshopInterest.mockResolvedValue({ status: 'interested', interested_at: null });
    api.markPrinterLimitNoticeSeen.mockResolvedValue({ ...over, notice_pending: false });
    const refreshed = vi.fn();
    show(<PrinterLimitNotice user={person} onUserUpdate={refreshed} />);

    fireEvent.click(await screen.findByRole('button', { name: 'workshop.limit.want' }));

    await waitFor(() => expect(refreshed).toHaveBeenCalled());
    expect(api.joinWorkshopInterest).toHaveBeenCalledTimes(1);
    expect(api.markPrinterLimitNoticeSeen).toHaveBeenCalledTimes(1);
  });

  it('lets an administrator switch the boundary to observation', async () => {
    api.adminPrinterLimit.mockResolvedValue({ mode: 'off', free_printers: 4 });
    api.setAdminPrinterLimit.mockResolvedValue({ mode: 'observe', free_printers: 4 });
    show(<AdminPrinterLimit />);

    const save = await screen.findByRole('button', { name: 'adminStats.printerLimit.save' });
    // Nothing to save until something changes.
    expect(save).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: /adminStats.printerLimit.mode.observe/ }));
    fireEvent.click(save);

    await waitFor(() =>
      expect(api.setAdminPrinterLimit).toHaveBeenCalledWith({ mode: 'observe', free_printers: 4 }),
    );
  });
});
