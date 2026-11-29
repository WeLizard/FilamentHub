import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { FeedbackThreadView } from './FeedbackThreadView';

const mocks = vi.hoisted(() => ({ get: vi.fn(), reply: vi.fn(), replyWithImages: vi.fn() }));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, options?: Record<string, unknown>) => options ? `${key} ${Object.values(options).join(' ')}` : key,
  }),
}));
vi.mock('../api/client', () => ({ feedbackAPI: mocks }));
vi.mock('./Toast', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const feedback = {
  id: 17,
  user_id: 4,
  user_username: 'maker',
  type: 'bug' as const,
  subject: 'Printer setup',
  message: 'Original request',
  email: null,
  source: null,
  source_url: null,
  source_id: null,
  status: 'open' as const,
  admin_response: null,
  admin_response_at: null,
  responded_by: null,
  created_at: '2026-11-29T10:00:00Z',
  updated_at: '2026-11-29T10:00:00Z',
  messages: [],
};

function mount() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter><FeedbackThreadView feedbackId={17} /></MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('feedback thread image reply', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.get.mockResolvedValue(feedback);
    mocks.reply.mockResolvedValue(feedback);
    mocks.replyWithImages.mockResolvedValue(feedback);
  });

  it('sends an image-only reply with an idempotency key', async () => {
    const { container } = mount();
    await screen.findByRole('button', { name: /feedback.attachImages/ });
    const input = container.querySelector<HTMLInputElement>('input[type="file"]')!;
    const image = new File(['png'], 'setup.png', { type: 'image/png' });
    fireEvent.change(input, { target: { files: [image] } });
    fireEvent.click(await screen.findByRole('button', { name: /feedbackThread.send$/ }));

    await waitFor(() => expect(mocks.replyWithImages).toHaveBeenCalledWith(17, {
      message: '',
      idempotency_key: expect.any(String),
      images: [image],
    }));
    expect(mocks.reply).not.toHaveBeenCalled();
  });
});
