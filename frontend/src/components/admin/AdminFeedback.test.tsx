import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { FeedbackDetail } from '../../types/api';
import { AdminFeedback } from './AdminFeedback';
import type { AgentDraft } from './agentDrafts';

const mocks = vi.hoisted(() => ({
  list: vi.fn(),
  get: vi.fn(),
  update: vi.fn(),
  reply: vi.fn(),
  markRead: vi.fn(),
  remove: vi.fn(),
  downloadLog: vi.fn(),
  downloadBlob: vi.fn(),
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, options?: { emoji?: string }) =>
      options?.emoji ? `${key}:${options.emoji}` : key,
    i18n: { language: 'en' },
  }),
}));

vi.mock('../../api/client', () => ({
  adminFeedbackAPI: {
    list: (...args: unknown[]) => mocks.list(...args),
    get: (...args: unknown[]) => mocks.get(...args),
    update: (...args: unknown[]) => mocks.update(...args),
    reply: (...args: unknown[]) => mocks.reply(...args),
    markRead: (...args: unknown[]) => mocks.markRead(...args),
    delete: (...args: unknown[]) => mocks.remove(...args),
    downloadPluginLog: (...args: unknown[]) => mocks.downloadLog(...args),
  },
}));

vi.mock('../../utils/download', () => ({ downloadBlob: mocks.downloadBlob }));

vi.mock('../Toast', () => ({
  toast: {
    success: vi.fn(),
    error: vi.fn(),
    warning: vi.fn(),
  },
}));

const feedback: FeedbackDetail = {
  id: 17,
  user_id: 4,
  user_username: 'jaxon',
  type: 'bug',
  subject: 'Screenshot upload',
  message: 'The upload button is missing.',
  email: null,
  source: 'general',
  source_url: null,
  source_id: null,
  status: 'open',
  admin_response: null,
  admin_response_at: null,
  responded_by: null,
  created_at: '2026-08-27T08:00:00Z',
  updated_at: '2026-08-27T08:00:00Z',
  messages: [
    {
      id: 1,
      author_user_id: 4,
      author_type: 'user',
      message: 'The upload button is missing.',
      created_at: '2026-08-27T08:00:00Z',
    },
  ],
};

function renderFeedback(props: Parameters<typeof AdminFeedback>[0] = {}) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });

  return render(
    <QueryClientProvider client={queryClient}>
      <AdminFeedback {...props} />
    </QueryClientProvider>,
  );
}

describe('AdminFeedback emoji picker', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.list.mockResolvedValue({
      items: [feedback],
      total: 1,
      page: 1,
      size: 20,
      pages: 1,
    });
    mocks.get.mockResolvedValue(feedback);
  });

  it('inserts an emoji at the current selection in the response', async () => {
    renderFeedback();

    fireEvent.click(await screen.findByText(feedback.subject));

    const textarea = screen.getByPlaceholderText(
      'adminFeedback.modal_response_placeholder',
    ) as HTMLTextAreaElement;
    fireEvent.change(textarea, { target: { value: 'Hello world' } });
    textarea.setSelectionRange(6, 11);

    fireEvent.click(screen.getByRole('button', { name: 'emojiPicker.add' }));
    fireEvent.click(screen.getByRole('button', { name: 'emojiPicker.insert:👍' }));

    expect(textarea).toHaveValue('Hello 👍');
  });

  it('shows the account username instead of an internal numeric id', async () => {
    renderFeedback();

    expect(await screen.findByText(/jaxon/)).toBeInTheDocument();
    fireEvent.click(screen.getByText(feedback.subject));
    expect(await screen.findAllByText(/jaxon/)).toHaveLength(2);
    expect(screen.queryByText(/User #4|Пользователь #4/)).not.toBeInTheDocument();
  });

  it.each([
    ['https://evil.example/catalog?brand=3', '/catalog?brand=3'],
    ['https://evil.example//evil.example/login', '//evil.example/login'],
    ['javascript:alert(1)', null],
  ])('opens the source page %s on this site only', async (sourceUrl, path) => {
    const sent = { ...feedback, source_url: sourceUrl };
    mocks.list.mockResolvedValue({ items: [sent], total: 1, page: 1, size: 20, pages: 1 });
    mocks.get.mockResolvedValue(sent);
    renderFeedback();
    fireEvent.click(await screen.findByText(feedback.subject));

    await screen.findByRole('heading', { name: feedback.subject });
    const link = screen.queryByRole('link', { name: 'adminFeedback.sourcePage' });
    expect(link?.getAttribute('href') ?? null).toBe(path && window.location.origin + path);
  });

  it('keeps the search field mounted and focused while results reload', async () => {
    renderFeedback();
    const search = await screen.findByPlaceholderText('adminFeedback.search_placeholder');
    search.focus();

    fireEvent.change(search, { target: { value: '#17' } });
    await waitFor(() => (
      expect(mocks.list).toHaveBeenCalledWith(
        expect.objectContaining({ search: '#17', sort: 'attention' }),
        expect.anything(),
      )
    ));

    expect(screen.getByPlaceholderText('adminFeedback.search_placeholder')).toBe(search);
    expect(search).toHaveFocus();
  });

  it('sends pasted screenshots together with the reply', async () => {
    mocks.reply.mockResolvedValue(feedback);
    renderFeedback();

    fireEvent.click(await screen.findByText(feedback.subject));
    const textarea = screen.getByPlaceholderText('adminFeedback.modal_response_placeholder');
    const image = new File(['png'], 'screen.png', { type: 'image/png' });
    fireEvent.paste(textarea, { clipboardData: { files: [image] } });
    fireEvent.change(textarea, { target: { value: 'See the screenshot' } });
    fireEvent.click(screen.getByRole('button', { name: /adminFeedback.send$/ }));

    await waitFor(() => expect(mocks.reply).toHaveBeenCalledTimes(1));
    expect(mocks.reply).toHaveBeenCalledWith(17, expect.objectContaining({
      message: 'See the screenshot',
      images: [image],
    }));
    expect(mocks.update).not.toHaveBeenCalled();
  });

  it('sends a reply opened from an agent draft as that draft, so the proposal gets accepted', async () => {
    mocks.reply.mockResolvedValue(feedback);
    const onDraftDone = vi.fn();
    const draft: Extract<AgentDraft, { kind: 'feedback_reply' }> = {
      kind: 'feedback_reply', proposalId: 9, feedbackId: 17, payload: { message: 'Update to 0.3' },
    };
    renderFeedback({ draft, onDraftDone });

    const textarea = await screen.findByDisplayValue('Update to 0.3');
    fireEvent.change(textarea, { target: { value: 'Update to 0.3, please' } });
    fireEvent.click(screen.getByRole('button', { name: /adminFeedback.send$/ }));

    await waitFor(() => expect(mocks.reply).toHaveBeenCalledWith(17, expect.objectContaining({
      message: 'Update to 0.3, please',
      agent_proposal_id: 9,
    })));
    await waitFor(() => expect(onDraftDone).toHaveBeenCalledTimes(1));
  });

  it('explains a rejected attachment inline and keeps the valid screenshots', async () => {
    renderFeedback();

    fireEvent.click(await screen.findByText(feedback.subject));
    const textarea = screen.getByPlaceholderText('adminFeedback.modal_response_placeholder');
    const image = new File(['png'], 'screen.png', { type: 'image/png' });
    const note = new File(['text'], 'notes.txt', { type: 'text/plain' });
    fireEvent.paste(textarea, { clipboardData: { files: [image, note] } });

    expect(await screen.findByRole('alert')).toHaveTextContent('feedback.imageRejected');
    expect(screen.getByRole('button', { name: /adminFeedback.attachImages/ })).toHaveTextContent('1/4');
  });

  it('keeps the newly opened thread and its draft when an earlier reply finishes', async () => {
    const other: FeedbackDetail = { ...feedback, id: 18, subject: 'Second thread', messages: [] };
    let finishReply: (value: FeedbackDetail) => void = () => {};
    mocks.list.mockResolvedValue({ items: [feedback, other], total: 2, page: 1, size: 20, pages: 1 });
    mocks.get.mockImplementation((id: number) => Promise.resolve(id === 18 ? other : feedback));
    mocks.reply.mockReturnValue(new Promise((resolve) => { finishReply = resolve; }));
    renderFeedback();

    fireEvent.click(await screen.findByText(feedback.subject));
    const textarea = screen.getByPlaceholderText('adminFeedback.modal_response_placeholder');
    fireEvent.change(textarea, { target: { value: 'First answer' } });
    fireEvent.click(screen.getByRole('button', { name: /adminFeedback.send$/ }));
    await waitFor(() => expect(mocks.reply).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByText('Second thread'));
    fireEvent.change(
      screen.getByPlaceholderText('adminFeedback.modal_response_placeholder'),
      { target: { value: 'Draft for the second thread' } },
    );
    await waitFor(() => expect(mocks.get).toHaveBeenCalledWith(18));
    await act(async () => { finishReply(feedback); });

    expect(await screen.findByRole('button', { name: /adminFeedback.send$/ })).toBeEnabled();
    expect(screen.getByRole('heading', { name: 'Second thread' })).toBeInTheDocument();
    expect(screen.getByPlaceholderText('adminFeedback.modal_response_placeholder'))
      .toHaveValue('Draft for the second thread');
  });

  it('shows an attached plugin log as plain text only on request', async () => {
    const withLog = { ...feedback, plugin_log_size: 12_288 };
    const blob = new Blob(['FilamentHub plugin 0.2.0']);
    let finishThread: (value: FeedbackDetail) => void = () => {};
    mocks.list.mockResolvedValue({ items: [withLog], total: 1, page: 1, size: 20, pages: 1 });
    mocks.get.mockReturnValue(new Promise((resolve) => { finishThread = resolve; }));
    mocks.downloadLog.mockResolvedValue(blob);
    renderFeedback();

    fireEvent.click(await screen.findByText(feedback.subject));
    expect(screen.queryByText('FilamentHub plugin 0.2.0')).not.toBeInTheDocument();
    fireEvent.click(await screen.findByRole('button', { name: /adminFeedback.downloadPluginLog/ }));

    await waitFor(() => (
      expect(mocks.downloadBlob).toHaveBeenCalledWith(blob, 'feedback-17-plugin.log')
    ));
    expect(mocks.downloadLog).toHaveBeenCalledWith(17);
    expect(screen.queryByText('FilamentHub plugin 0.2.0')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'adminFeedback.showPluginLog' }));
    const openLog = await screen.findByText('FilamentHub plugin 0.2.0');

    // The thread arrives after the list row it was opened from: the log stays open.
    finishThread({ ...withLog, messages: [{ ...feedback.messages[0], message: 'The whole thread' }] });
    await screen.findByText('The whole thread');
    expect(openLog).toBeInTheDocument();
  });

  it('downloads the log from the chosen reply without opening the original log', async () => {
    const withLogs: FeedbackDetail = {
      ...feedback,
      plugin_log_size: 1000,
      messages: [
        ...feedback.messages,
        {
          ...feedback.messages[0],
          id: 2,
          message: 'Fresh diagnostics',
          plugin_log_size: 2048,
        },
      ],
    };
    const blob = new Blob(['Fresh plugin log']);
    mocks.list.mockResolvedValue({ items: [withLogs], total: 1, page: 1, size: 20, pages: 1 });
    mocks.get.mockResolvedValue(withLogs);
    mocks.downloadLog.mockResolvedValue(blob);
    renderFeedback();

    fireEvent.click(await screen.findByText(feedback.subject));
    await screen.findByText('Fresh diagnostics');
    const logs = screen.getAllByRole('button', { name: /adminFeedback.downloadPluginLog/ });
    expect(logs).toHaveLength(2);
    fireEvent.click(logs[1]);
    await waitFor(() => expect(mocks.downloadBlob).toHaveBeenCalledWith(blob, 'feedback-17-message-2-plugin.log'));
    expect(mocks.downloadLog).toHaveBeenCalledExactlyOnceWith(17, 2);
  });

});
