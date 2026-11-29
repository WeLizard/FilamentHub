import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { AdminFilamentCorrections } from './AdminFilamentCorrections';

const mocks = vi.hoisted(() => ({ list: vi.fn(), resolve: vi.fn() }));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, options?: Record<string, unknown>) => options ? `${key} ${Object.values(options).join(' ')}` : key,
    i18n: { language: 'en' },
  }),
}));
vi.mock('../../api/client', () => ({ adminFilamentCorrectionsAPI: mocks }));

const request = {
  id: 51,
  filament_id: 902,
  filament_name: 'Example PLA Orange',
  link: '/brands/example/filaments/pla-orange',
  request_message: 'Set the official orange shade to #E08020.',
  requester_name: 'Alex',
  source_urls: ['https://maker.example/products/pla', 'javascript:alert(1)'],
  created_at: '2026-11-29T10:00:00Z',
  status: 'pending' as const,
  resolution_reason: null,
};

function mount() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(<QueryClientProvider client={client}><AdminFilamentCorrections /></QueryClientProvider>);
}

describe('filament correction queue', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.list.mockResolvedValue({ items: [request], total: 1, offset: 0, size: 20 });
    mocks.resolve.mockResolvedValue({ ...request, status: 'applied' });
  });

  it('shows the full request and only safe source links', async () => {
    mount();
    expect(await screen.findByText(request.request_message)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'https://maker.example/products/pla' })).toHaveAttribute('href', 'https://maker.example/products/pla');
    expect(screen.queryByRole('link', { name: 'javascript:alert(1)' })).not.toBeInTheDocument();
  });

  it('applies reviewed values and includes the decision note', async () => {
    mount();
    fireEvent.change(await screen.findByPlaceholderText('#RRGGBB'), { target: { value: '#e08020' } });
    fireEvent.change(screen.getByLabelText('adminFilamentCorrections.decisionNote'), { target: { value: 'Confirmed in manufacturer catalog.' } });
    fireEvent.click(screen.getByRole('button', { name: /adminFilamentCorrections.apply$/ }));
    await waitFor(() => expect(mocks.resolve).toHaveBeenCalledWith(51, {
      action: 'apply', color_hex: '#E08020', reason: 'Confirmed in manufacturer catalog.',
    }));
  });

  it('accepts a six-digit HEX value without the optional hash', async () => {
    mount();
    fireEvent.change(await screen.findByPlaceholderText('#RRGGBB'), { target: { value: 'e08020' } });
    fireEvent.click(screen.getByRole('button', { name: /adminFilamentCorrections.apply$/ }));
    await waitFor(() => expect(mocks.resolve).toHaveBeenCalledWith(51, {
      action: 'apply', color_hex: '#E08020',
    }));
  });

  it('does not silently apply around an invalid HEX value', async () => {
    mount();
    fireEvent.change(await screen.findByPlaceholderText('#RRGGBB'), { target: { value: '#GGGGGG' } });
    fireEvent.change(screen.getByLabelText('adminFilamentCorrections.transparency'), { target: { value: 'true' } });
    expect(screen.getByRole('button', { name: /adminFilamentCorrections.apply$/ })).toBeDisabled();
  });

  it('requires a reason to reject a request', async () => {
    mount();
    const reject = await screen.findByRole('button', { name: 'adminFilamentCorrections.reject' });
    expect(reject).toBeDisabled();
    fireEvent.change(screen.getByLabelText('adminFilamentCorrections.decisionNote'), { target: { value: 'Source does not support the proposed value.' } });
    fireEvent.click(reject);
    await waitFor(() => expect(mocks.resolve).toHaveBeenCalledWith(51, {
      action: 'reject', reason: 'Source does not support the proposed value.',
    }));
  });

  it('allows rejecting a request when its filament was deleted', async () => {
    mocks.list.mockResolvedValue({
      items: [{ ...request, filament_id: null, link: null }], total: 1, offset: 0, size: 20,
    });
    mount();
    expect(await screen.findByText('adminFilamentCorrections.filamentUnavailable')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('adminFilamentCorrections.decisionNote'), { target: { value: 'Material is no longer in the catalog.' } });
    fireEvent.click(screen.getByRole('button', { name: 'adminFilamentCorrections.reject' }));
    await waitFor(() => expect(mocks.resolve).toHaveBeenCalledWith(51, {
      action: 'reject', reason: 'Material is no longer in the catalog.',
    }));
  });
});
