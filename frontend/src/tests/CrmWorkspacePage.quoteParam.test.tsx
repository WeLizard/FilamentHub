import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { CrmWorkspacePage } from '../pages/CrmWorkspacePage';
import type { CrmQuoteDetail, CrmWorkspaceSummary } from '../types/api';

const mocks = vi.hoisted(() => ({
  getQuote: vi.fn(),
}));

const summary: CrmWorkspaceSummary = {
  customers_total: 0,
  quotes_draft: 0,
  quotes_sent: 0,
  quotes_accepted: 0,
  orders_active: 0,
  orders_completed: 0,
  amount_awaiting_decision: {},
  accepted_amount: {},
  revenue_month: {},
  revenue_by_month: [],
};

const createdAt = '2026-09-12T12:00:00Z';
const quote: CrmQuoteDetail = {
  id: 42,
  number: 'KP-42',
  title: 'Quote from the link',
  status: 'draft',
  currency: 'RUB',
  customer_id: null,
  customer: null,
  valid_until: null,
  sent_at: null,
  accepted_at: null,
  rejected_at: null,
  created_at: createdAt,
  updated_at: createdAt,
  current_version: {
    id: 1,
    version_number: 1,
    source_history_id: null,
    shared_quote_id: null,
    seller_snapshot: {},
    customer_snapshot: {},
    calculation_snapshot: null,
    payment_terms: null,
    disclaimer_mode: 'not_offer',
    subtotal: 0,
    tax_total: 0,
    grand_total: 0,
    html_content: null,
    lines: [],
    created_at: createdAt,
  },
  order: null,
  events: [],
  versions: [],
};

vi.mock('../contexts/AuthContext', () => ({
  useAuth: () => ({ user: { currency: 'RUB' } }),
}));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }),
}));
vi.mock('../hooks/useUserCurrency', () => ({ useUserCurrency: () => ({ currency: 'RUB' }) }));
vi.mock('../api/client', () => {
  const empty = () => Promise.resolve({ items: [], total: 0, page: 1, size: 20 });
  const crmAPI = new Proxy({} as Record<string, unknown>, {
    get: (_target, name) => {
      if (name === 'getQuote') return mocks.getQuote;
      if (name === 'getSummary') return async () => summary;
      return empty;
    },
  });
  return { crmAPI, spoolsAPI: new Proxy({}, { get: () => empty }) };
});

function renderAt(url: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[url]}><CrmWorkspacePage /></MemoryRouter>
    </QueryClientProvider>,
  );
}

async function waitForWorkspace() {
  await screen.findByText('crmWorkspace.quotes.emptyTitle');
  await waitFor(() => {
    for (const tab of ['quotes', 'orders', 'customers']) {
      expect(screen.getByText(`crmWorkspace.tabs.${tab}`).closest('button')).toHaveTextContent(/0$/);
    }
    expect(screen.getByText('crmWorkspace.metrics.accepted').parentElement?.nextElementSibling).toHaveTextContent('0');
  });
}

describe('CRM workspace ?quote= link', () => {
  beforeEach(() => {
    mocks.getQuote.mockReset().mockResolvedValue(quote);
  });

  it('opens the quote named in the link', async () => {
    renderAt('/workspace?quote=42');
    expect(await screen.findByRole('heading', { name: quote.title })).toBeInTheDocument();
    expect(mocks.getQuote).toHaveBeenCalledWith(42);
    expect(mocks.getQuote).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: 'common.close' }));
    await waitForWorkspace();
  });

  it.each(['0', '-3', 'abc', '1.5', '', '12abc', '99999999999'])('ignores the invalid value %j', async (value) => {
    renderAt(`/workspace?quote=${value}`);
    await waitForWorkspace();
    expect(mocks.getQuote).not.toHaveBeenCalled();
  });
});
