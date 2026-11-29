import { fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { FeedbackImagePicker } from './FeedbackImagePicker';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

function ControlledPicker() {
  const [files, setFiles] = useState<File[]>([]);
  return <FeedbackImagePicker files={files} onChange={setFiles} />;
}

describe('feedback image picker', () => {
  it('accepts up to four supported images within the 16 MB total cap', () => {
    const { container } = render(<ControlledPicker />);
    const input = container.querySelector<HTMLInputElement>('input[type="file"]')!;
    const images = [
      new File([new Uint8Array(8 * 1024 * 1024)], 'one.png', { type: 'image/png' }),
      new File([new Uint8Array(8 * 1024 * 1024)], 'two.jpg', { type: 'image/jpeg' }),
      new File(['x'], 'three.webp', { type: 'image/webp' }),
    ];

    fireEvent.change(input, { target: { files: images } });

    expect(screen.getByText('feedback.imagesTotalLimit')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /feedback.attachImages/ })).toHaveTextContent('2/4');
    expect(screen.getByRole('img', { name: 'one.png' })).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'two.jpg' })).toBeInTheDocument();
  });

  it('rejects unsupported files and files above the per-image limit', () => {
    const { container } = render(<ControlledPicker />);
    const input = container.querySelector<HTMLInputElement>('input[type="file"]')!;
    const textFile = new File(['notes'], 'notes.txt', { type: 'text/plain' });
    const oversized = new File([new Uint8Array(8 * 1024 * 1024 + 1)], 'large.png', { type: 'image/png' });

    fireEvent.change(input, { target: { files: [textFile, oversized] } });

    expect(screen.getByRole('alert')).toHaveTextContent('feedback.imageRejected');
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
  });

  it('accepts pasted images and leaves plain-text paste untouched', () => {
    const { container } = render(<ControlledPicker />);
    const picker = container.firstElementChild!;
    const image = new File(['png'], 'pasted.png', { type: 'image/png' });
    const imagePaste = new Event('paste', { bubbles: true, cancelable: true });
    Object.defineProperty(imagePaste, 'clipboardData', {
      value: { items: [{ kind: 'file', type: 'image/png', getAsFile: () => image }] },
    });

    fireEvent(picker, imagePaste);

    expect(imagePaste.defaultPrevented).toBe(true);
    expect(screen.getByRole('img', { name: 'pasted.png' })).toBeInTheDocument();

    const textPaste = new Event('paste', { bubbles: true, cancelable: true });
    Object.defineProperty(textPaste, 'clipboardData', { value: { items: [] } });
    fireEvent(picker, textPaste);
    expect(textPaste.defaultPrevented).toBe(false);
  });
});
