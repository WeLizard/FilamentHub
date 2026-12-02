import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { FeedbackModal } from './FeedbackModal';

const mocks = vi.hoisted(() => ({
  create: vi.fn(),
  createWithImages: vi.fn(),
  listMy: vi.fn(),
  readLog: vi.fn(),
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock('../contexts/AuthContext', () => ({
  useAuth: () => ({ user: { id: 7, username: 'maker', role: 'user' } }),
}));
vi.mock('../api/client', () => ({ feedbackAPI: { create: mocks.create, createWithImages: mocks.createWithImages, listMy: mocks.listMy } }));
vi.mock('../utils/pluginBridge', () => ({ requestPluginDiagnosticLog: mocks.readLog }));
vi.mock('./FeedbackThreadView', () => ({
  FeedbackThreadView: ({ feedbackId, compact, attachPluginLog }: { feedbackId: number; compact?: boolean; attachPluginLog?: boolean }) => (
    <div data-testid="feedback-thread" data-compact={compact} data-attach-plugin-log={attachPluginLog}>Thread {feedbackId}</div>
  ),
}));

const renderReport = () => render(
  <FeedbackModal
    isOpen
    onClose={vi.fn()}
    initialType="bug"
    initialSubject="Problem in the OrcaSlicer plugin"
    initialMessage="Sync did not fully complete"
    source="orca_plugin"
    attachPluginLog
  />,
);

describe('plugin problem report', () => {
  beforeEach(() => {
    mocks.create.mockReset().mockResolvedValue({});
    mocks.createWithImages.mockReset().mockResolvedValue({});
    mocks.listMy.mockReset().mockResolvedValue({ items: [], total: 0, page: 1, size: 50, pages: 0 });
    mocks.readLog.mockReset().mockResolvedValue('FilamentHub plugin 0.2.0\nsync done');
  });

  it('opens the new request form by default without fetching history', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <FeedbackModal isOpen onClose={vi.fn()} showHub />
      </QueryClientProvider>,
    );

    expect(await screen.findByLabelText(/feedback.subjectLabel/)).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'feedbackHub.newRequest' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getAllByRole('tab')[0]).toHaveAccessibleName('feedbackHub.newRequest');
    expect(mocks.listMy).not.toHaveBeenCalled();
  });

  it('loads an empty history only after the account opens it', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <FeedbackModal isOpen onClose={vi.fn()} showHub />
      </QueryClientProvider>,
    );

    expect(screen.queryByText('feedbackHub.empty')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('tab', { name: 'feedbackHub.myRequests' }));
    expect(await screen.findByText('feedbackHub.empty')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'feedbackHub.newRequest' }));
    expect(await screen.findByLabelText(/feedback.subjectLabel/)).toBeInTheDocument();
  });

  it('opens an existing thread and returns to the list inside the same modal', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    mocks.listMy.mockResolvedValue({
      items: [{
        id: 42,
        user_id: 7,
        user_username: 'maker',
        type: 'bug',
        subject: 'Previous request',
        message: 'Original details',
        email: null,
        source: null,
        source_url: null,
        source_id: null,
        status: 'open',
        admin_response: null,
        admin_response_at: null,
        responded_by: null,
        created_at: '2026-11-29T10:00:00Z',
        updated_at: '2026-11-29T10:00:00Z',
      }],
      total: 1,
      page: 1,
      size: 50,
      pages: 1,
    });
    const onClose = vi.fn();
    render(
      <QueryClientProvider client={client}>
        <FeedbackModal isOpen onClose={onClose} showHub attachPluginLog />
      </QueryClientProvider>,
    );

    expect(screen.getByLabelText(/feedback.subjectLabel/)).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: 'feedbackThread.attachPluginLog' })).not.toBeChecked();
    expect(mocks.listMy).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('tab', { name: 'feedbackHub.myRequests' }));
    const previousRequest = await screen.findByRole('button', { name: /Previous request/ });
    expect(mocks.listMy).toHaveBeenCalledWith({ page: 1, size: 50 });
    expect(mocks.readLog).not.toHaveBeenCalled();
    fireEvent.click(previousRequest);
    expect(await screen.findByTestId('feedback-thread')).toHaveTextContent('Thread 42');
    expect(screen.getByTestId('feedback-thread')).toHaveAttribute('data-compact', 'true');
    expect(screen.getByTestId('feedback-thread')).toHaveAttribute('data-attach-plugin-log', 'true');
    expect(document.querySelectorAll('[data-modal-overlay]')).toHaveLength(1);
    expect(mocks.readLog).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'feedbackHub.backToList' }));
    expect(await screen.findByText('Previous request')).toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
  });

  it('sends the plugin log with the report', async () => {
    renderReport();

    await screen.findByText('feedback.pluginLog.attached');
    fireEvent.click(screen.getByRole('button', { name: /feedback.send/ }));

    await waitFor(() => expect(mocks.create).toHaveBeenCalledWith(expect.objectContaining({
      type: 'bug',
      source: 'orca_plugin',
      plugin_log: 'FilamentHub plugin 0.2.0\nsync done',
    })));
  });

  it('leaves the log out once the person removes it', async () => {
    renderReport();

    await screen.findByText('feedback.pluginLog.attached');
    fireEvent.click(screen.getByRole('button', { name: 'feedback.pluginLog.remove' }));
    fireEvent.click(screen.getByRole('button', { name: /feedback.send/ }));

    await waitFor(() => expect(mocks.create).toHaveBeenCalledWith(expect.objectContaining({
      plugin_log: null,
    })));
  });

  it('sends selected images with the full report payload and retains the plugin log', async () => {
    renderReport();

    await screen.findByText('feedback.pluginLog.attached');
    const image = new File(['png'], 'screen.png', { type: 'image/png' });
    const input = document.querySelector<HTMLInputElement>('input[type="file"]');
    expect(input).not.toBeNull();
    fireEvent.change(input!, { target: { files: [image] } });
    await screen.findByRole('img', { name: 'screen.png' });
    fireEvent.click(screen.getByRole('button', { name: /feedback.send/ }));

    await waitFor(() => expect(mocks.createWithImages).toHaveBeenCalledWith({
      payload: expect.objectContaining({
        type: 'bug',
        subject: 'Problem in the OrcaSlicer plugin',
        message: 'Sync did not fully complete',
        plugin_log: 'FilamentHub plugin 0.2.0\nsync done',
      }),
      images: [image],
    }));
    expect(mocks.create).not.toHaveBeenCalled();
  });
});
