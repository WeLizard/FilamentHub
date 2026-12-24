import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { UserSpool } from '../api/client';
import { SpoolUsageModal } from './SpoolUsageModal';
import { toast } from './Toast';

const api = vi.hoisted(() => ({
  usage: vi.fn(),
  revertUsage: vi.fn(),
  translate: vi.fn((key: string, _params?: unknown) => key),
}));

vi.mock('../api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../api/client')>()),
  spoolsAPI: {
    usage: api.usage,
    revertUsage: api.revertUsage,
  },
}));
vi.mock('react-i18next', async (importOriginal) => ({
  ...(await importOriginal<typeof import('react-i18next')>()),
  useTranslation: () => ({
    t: (key: string, params?: unknown) => api.translate(key, params),
    i18n: { language: 'en' },
  }),
}));
vi.mock('./ModalOverlay', () => ({
  ModalOverlay: ({ children }: { children: ReactNode }) => <div role="dialog">{children}</div>,
}));
vi.mock('./Toast', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const spool = {
  id: 41,
  initial_weight_g: 1000,
  used_weight_g: 20,
  filament: { name: 'PLA' },
} as UserSpool;

function renderModal() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <SpoolUsageModal spool={spool} isOpen onClose={vi.fn()} />
    </QueryClientProvider>,
  );
}

describe('returning a write-off to the spool', () => {
  const openConfirmation = async () => {
    api.usage.mockResolvedValue([{
      id: 5, event_type: 'manual_use', delta_weight_g: 30,
      remaining_weight_g: 950, device_name: null, job_ref: null,
      created_at: '2026-09-19T10:00:00Z', meta: null,
    }]);
    renderModal();
    fireEvent.click(await screen.findByTitle('spoolUsage.revert'));
    return screen.getByText('spoolUsage.revert', { selector: 'button' });
  };

  it('returns the chosen record of this very spool', async () => {
    api.revertUsage.mockResolvedValue({});
    fireEvent.click(await openConfirmation());

    await waitFor(() => expect(api.revertUsage).toHaveBeenCalledWith(41, 5));
    await waitFor(() => expect(screen.queryByText('spoolUsage.confirmRevert')).not.toBeInTheDocument());
  });

  it('says so when the grams were not returned', async () => {
    api.revertUsage.mockRejectedValue(new Error('offline'));
    fireEvent.click(await openConfirmation());

    await waitFor(() => expect(toast.error).toHaveBeenCalled());
  });
});

describe('SpoolUsageModal warnings', () => {
  it('does not offer to return grams from an unapplied estimate', async () => {
    api.usage.mockResolvedValue([{
      id: 5, event_type: 'print_estimate', delta_weight_g: 30,
      remaining_weight_g: null, device_name: 'Printer', job_ref: null,
      created_at: '2026-09-19T10:00:00Z', meta: null,
    }]);
    renderModal();
    await screen.findByText('spoolUsage.source.print_estimate');
    expect(screen.queryByTitle('spoolUsage.revert')).not.toBeInTheDocument();
    expect(screen.getByText('≈30 spoolUsage.grams')).toBeInTheDocument();
  });
  beforeEach(() => {
    api.usage.mockReset();
    api.revertUsage.mockReset();
  });

  it('does not warn when the reported amount equals the applied amount', async () => {
    api.usage.mockResolvedValue([{
      id: 1, event_type: 'printer_report', delta_weight_g: 20,
      remaining_weight_g: 980, device_name: 'Printer', job_ref: null,
      created_at: '2026-09-19T10:00:00Z',
      meta: { reported_weight_g: 20 },
    }]);
    renderModal();

    await screen.findByText('Printer');
    expect(screen.queryByText('spoolUsage.warnReported')).not.toBeInTheDocument();
  });

  it.each([
    ['already_in_balance', 'spoolUsage.alreadyInBalance'],
    ['needs_reconciliation', 'spoolUsage.needsReconciliation'],
    ['prorated_after_balance', 'spoolUsage.proratedAfterBalance'],
  ])('shows the precise %s accounting warning', async (balanceAccounting, key) => {
    api.usage.mockResolvedValue([{
      id: 2, event_type: 'printer_report', delta_weight_g: 20,
      remaining_weight_g: 980, device_name: 'Printer', job_ref: null,
      created_at: '2026-09-19T10:00:00Z',
      meta: { reported_weight_g: 25, balance_accounting: balanceAccounting },
    }]);
    renderModal();

    expect(await screen.findByText(key)).toBeInTheDocument();
    expect(screen.queryByText('spoolUsage.warnReported')).not.toBeInTheDocument();
  });

  it('formats prorated amounts with the shared weight formatter', async () => {
    api.usage.mockResolvedValue([{
      id: 5, event_type: 'printer_report', delta_weight_g: 0.35,
      remaining_weight_g: 980, device_name: 'Printer', job_ref: null,
      created_at: '2026-09-19T10:00:00Z',
      meta: { reported_weight_g: 25.04, balance_accounting: 'prorated_after_balance' },
    }]);
    renderModal();

    await screen.findByText('spoolUsage.proratedAfterBalance');
    expect(api.translate).toHaveBeenCalledWith('spoolUsage.proratedAfterBalance', {
      reported: '25',
      charged: '0.35',
    });
  });

  it('explains an unreconciled report that carried no source time', async () => {
    api.usage.mockResolvedValue([{
      id: 4, event_type: 'printer_report', delta_weight_g: 0,
      remaining_weight_g: 980, device_name: 'Printer', job_ref: null,
      created_at: '2026-09-19T10:00:00Z',
      meta: {
        reported_weight_g: 25,
        balance_accounting: 'needs_reconciliation',
        source_time_known: false,
      },
    }]);
    renderModal();

    expect(await screen.findByText('spoolUsage.needsReconciliationNoTime')).toBeInTheDocument();
  });

  it('labels an estimated printer report even when a device name is present', async () => {
    api.usage.mockResolvedValue([{
      id: 3, event_type: 'printer_report', delta_weight_g: 30,
      remaining_weight_g: 950, device_name: 'Printer', job_ref: 'job-3',
      created_at: '2026-09-19T10:00:00Z',
      meta: { consumption_kind: 'estimated', estimate_source: 'slicer_progress' },
    }]);
    renderModal();

    expect(await screen.findByText('Printer · spoolUsage.source.estimateSlicerProgress')).toBeInTheDocument();
    expect(screen.getByText('≈−30 spoolUsage.grams')).toBeInTheDocument();
    expect(screen.getByText('spoolUsage.estimatedApplied')).toBeInTheDocument();
  });

  it('shows fractional estimated usage without treating float noise as a shortfall', async () => {
    api.usage.mockResolvedValue([{
      id: 7, event_type: 'printer_report', delta_weight_g: 1.3153999999999968,
      remaining_weight_g: 893.6846, device_name: 'Bambu Lab P2S', job_ref: 'job-7',
      created_at: '2026-09-19T17:12:00Z',
      meta: {
        reported_weight_g: 1.3154,
        consumption_kind: 'estimated',
        estimate_source: 'slicer_progress',
      },
    }]);
    renderModal();

    expect(await screen.findByText('≈−1.3 spoolUsage.grams')).toBeInTheDocument();
    expect(screen.getByText('→ 893.7 spoolUsage.grams')).toBeInTheDocument();
    expect(screen.queryByText('spoolUsage.warnEstimatedShortfall')).not.toBeInTheDocument();
    expect(screen.queryByText('spoolUsage.warnReported')).not.toBeInTheDocument();
  });

  it('shows small printer-reported usage instead of rounding it to zero', async () => {
    api.usage.mockResolvedValue([{
      id: 9, event_type: 'printer_report', delta_weight_g: 0.284,
      remaining_weight_g: 799.716, device_name: 'Voron 2.4 350', job_ref: 'job-9',
      created_at: '2026-09-19T17:37:00Z',
      meta: { reported_weight_g: 0.284, consumption_source: 'extruder_counter' },
    }]);
    renderModal();

    expect(await screen.findByText('−0.28 spoolUsage.grams')).toBeInTheDocument();
    expect(screen.getByText('→ 799.7 spoolUsage.grams')).toBeInTheDocument();
    expect(screen.queryByText('spoolUsage.warnReported')).not.toBeInTheDocument();
  });

  it('describes a real estimated shortfall as an estimate', async () => {
    api.usage.mockResolvedValue([{
      id: 8, event_type: 'printer_report', delta_weight_g: 4,
      remaining_weight_g: 0, device_name: 'Bambu Lab P2S', job_ref: 'job-8',
      created_at: '2026-09-19T17:12:00Z',
      meta: {
        reported_weight_g: 10.5,
        consumption_kind: 'estimated',
        estimate_source: 'slicer_progress',
      },
    }]);
    renderModal();

    expect(await screen.findByText('spoolUsage.warnEstimatedShortfall')).toBeInTheDocument();
    expect(screen.queryByText('spoolUsage.warnReported')).not.toBeInTheDocument();
  });

  it.each([
    ['reverted', 10, { consumption_kind: 'estimated', estimate_source: 'slicer_gcode', reverted: true }],
    ['reconciliation', 10, {
      consumption_kind: 'estimated', estimate_source: 'slicer_gcode',
      balance_accounting: 'needs_reconciliation',
    }],
    ['already in balance with no applied delta', 0, {
      consumption_kind: 'estimated', estimate_source: 'slicer_gcode',
      balance_accounting: 'already_in_balance',
    }],
  ])('does not call an estimate applied when %s', async (_reason, delta, meta) => {
    api.usage.mockResolvedValue([{
      id: 6, event_type: 'printer_report', delta_weight_g: delta,
      remaining_weight_g: 1000 - delta, device_name: 'Printer', job_ref: 'job-6',
      created_at: '2026-09-19T10:00:00Z', meta,
    }]);
    renderModal();

    await screen.findByText(/Printer · spoolUsage\.source\.estimateSlicerGcode/);
    expect(screen.queryByText('spoolUsage.estimatedApplied')).not.toBeInTheDocument();
  });

  it('labels opening balance separately without showing a drift warning', async () => {
    api.usage.mockResolvedValue([{
      id: 4, event_type: 'reconcile_adjust', delta_weight_g: 5,
      remaining_weight_g: 995, device_name: null, job_ref: null,
      created_at: '2026-09-19T10:00:00Z',
      meta: {
        reason: 'opening_balance',
        balance_observed_at: '2026-09-19T10:00:00Z',
        measured_remaining_g: 995,
      },
    }]);
    renderModal();

    expect(await screen.findByText('spoolUsage.source.opening_balance')).toBeInTheDocument();
    expect(screen.queryByText('spoolUsage.driftUnder')).not.toBeInTheDocument();
    expect(screen.queryByText('spoolUsage.driftOver')).not.toBeInTheDocument();
  });
});
