import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { FeedbackThreadView } from './FeedbackThreadView';

const mocks = vi.hoisted(() => ({ get: vi.fn(), reply: vi.fn(), replyWithImages: vi.fn(), capture: vi.fn() }));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, options?: Record<string, unknown>) => options ? `${key} ${Object.values(options).join(' ')}` : key,
  }),
}));
vi.mock('../api/client', () => ({ feedbackAPI: mocks }));
vi.mock('../utils/pluginBridge', () => ({ isPluginEmbed: () => false, requestPluginDiagnosticLog: mocks.capture }));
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

function mount(attachPluginLog = false) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter><FeedbackThreadView feedbackId={17} attachPluginLog={attachPluginLog} /></MemoryRouter>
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

  it('renders known Neiri tokens and sends a selected Benchy as text', async () => {
    mocks.get.mockResolvedValue({
      ...feedback,
      messages: [{
        id: 1,
        author_type: 'user',
        created_at: feedback.created_at,
        message: 'Printer :neiri:printer: :neiri:unknown:',
        attachments: [],
      }],
    });
    mount();
    const printer = await screen.findByRole('img', { name: 'emojiPicker.neiriNames.printer' });
    expect(printer).toHaveAttribute('src', '/brand/mascot/emoji/printer.png');
    expect(screen.getByText(/:neiri:unknown:/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'emojiPicker.add' }));
    fireEvent.click(screen.getByRole('tab', { name: 'emojiPicker.neiriTab' }));
    fireEvent.click(screen.getByRole('button', { name: 'emojiPicker.insertNeiri emojiPicker.neiriNames.benchy' }));
    fireEvent.click(screen.getByRole('button', { name: 'feedbackThread.send' }));
    await waitFor(() => expect(mocks.reply).toHaveBeenCalledWith(17, {
      message: ':neiri:benchy:',
      idempotency_key: expect.any(String),
    }));
  });

  it('sends an image-only reply with an idempotency key', async () => {
    const { container } = mount();
    await screen.findByRole('button', { name: /feedback.attachImages/ });
    const input = container.querySelector<HTMLInputElement>('input[type="file"]')!;
    const image = new File(['png'], 'setup.png', { type: 'image/png' });
    fireEvent.change(input, { target: { files: [image] } });
    await screen.findByRole('img', { name: 'setup.png' });
    fireEvent.click(screen.getByRole('button', { name: /feedbackThread.send$/ }));

    await waitFor(() => expect(mocks.replyWithImages).toHaveBeenCalledWith(17, {
      message: '',
      idempotency_key: expect.any(String),
      images: [image],
    }));
    expect(mocks.reply).not.toHaveBeenCalled();
  });

  it('keeps the picture when Send is pressed the instant it appears', async () => {
    const { container } = mount();
    await screen.findByRole('button', { name: /feedback.attachImages/ });
    const input = container.querySelector<HTMLInputElement>('input[type="file"]')!;
    const image = new File(['png'], 'setup.png', { type: 'image/png' });
    // Press Send in the same tick the preview gets into the page, before
    // anything else has had a chance to run.
    let pressed = false;
    const preview = new MutationObserver(() => {
      if (pressed || !screen.queryByRole('img', { name: 'setup.png' })) return;
      pressed = true;
      fireEvent.click(screen.getByRole('button', { name: /feedbackThread.send$/ }));
    });
    preview.observe(container, { childList: true, subtree: true });
    fireEvent.change(input, { target: { files: [image] } });
    await waitFor(() => expect(pressed).toBe(true));
    preview.disconnect();

    await waitFor(() => expect(mocks.replyWithImages).toHaveBeenCalledWith(17, {
      message: '',
      idempotency_key: expect.any(String),
      images: [image],
    }));
    expect(mocks.reply).not.toHaveBeenCalled();
  });

  it('captures a fresh log each time and sends it to the selected conversation', async () => {
    mocks.capture.mockResolvedValueOnce('first capture').mockResolvedValueOnce('fresh capture after retry');
    mount(true);
    const captureButton = await screen.findByRole('button', { name: 'feedbackThread.attachPluginLog' });
    expect(mocks.capture).not.toHaveBeenCalled();
    fireEvent.click(captureButton);
    await screen.findByRole('button', { name: 'feedback.pluginLog.show' });
    fireEvent.click(screen.getByRole('button', { name: 'feedback.pluginLog.remove' }));
    fireEvent.click(screen.getByRole('button', { name: 'feedbackThread.attachPluginLog' }));
    fireEvent.click(await screen.findByRole('button', { name: 'feedback.pluginLog.show' }));
    expect(screen.getByText('fresh capture after retry')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'feedbackThread.send' }));
    await waitFor(() => expect(mocks.reply).toHaveBeenCalledWith(17, {
      message: '',
      idempotency_key: expect.any(String),
      plugin_log: 'fresh capture after retry',
    }));
  });

});
