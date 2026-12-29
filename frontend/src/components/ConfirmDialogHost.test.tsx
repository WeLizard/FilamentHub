import { act, fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { ConfirmDialogHost } from './ConfirmDialogHost';
import { askConfirmation, askForText } from '../utils/confirmation';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

describe('confirmation asked from a handler', () => {
  it('lets the action through only when the person confirmed', async () => {
    render(<ConfirmDialogHost />);

    let answer: Promise<boolean> = Promise.resolve(false);
    act(() => { answer = askConfirmation({ message: 'Delete the preset?', confirmText: 'Delete' }); });
    fireEvent.click(screen.getByRole('button', { name: 'confirmModal.cancel' }));
    await expect(answer).resolves.toBe(false);
    expect(screen.queryByText('Delete the preset?')).not.toBeInTheDocument();

    act(() => { answer = askConfirmation({ message: 'Delete the preset?', confirmText: 'Delete' }); });
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    await expect(answer).resolves.toBe(true);
  });

  it('does not take an empty reason', async () => {
    render(<ConfirmDialogHost />);

    let reason: Promise<string | null> = Promise.resolve(null);
    act(() => { reason = askForText({ message: 'PLA', textLabel: 'Reason', confirmText: 'Reject' }); });
    expect(screen.getByRole('button', { name: 'Reject' })).toBeDisabled();

    fireEvent.change(screen.getByLabelText('Reason'), { target: { value: '  too hot ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Reject' }));
    await expect(reason).resolves.toBe('too hot');
  });
});
