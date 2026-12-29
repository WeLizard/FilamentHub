import { fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { FeedbackImageButton, FeedbackImageDropZone, FeedbackImageList } from './FeedbackImagePicker';
import { useFeedbackImages } from '../hooks/useFeedbackImages';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

function MessageForm() {
  const [files, setFiles] = useState<File[]>([]);
  const intake = useFeedbackImages(files, setFiles);
  return (
    <FeedbackImageDropZone intake={intake}>
      <textarea aria-label="message" />
      <FeedbackImageButton files={files} intake={intake} />
      <FeedbackImageList files={files} intake={intake} />
    </FeedbackImageDropZone>
  );
}

function dropEvent(type: string, files: File[]) {
  const event = new Event(type, { bubbles: true, cancelable: true });
  Object.defineProperty(event, 'dataTransfer', {
    value: {
      files,
      items: files.map((file) => ({ kind: 'file', type: file.type, getAsFile: () => file })),
      types: ['Files'],
    },
  });
  return event;
}

describe('feedback image intake', () => {
  it('accepts up to four supported images within the 16 MB total cap', async () => {
    const { container } = render(<MessageForm />);
    const input = container.querySelector<HTMLInputElement>('input[type="file"]')!;
    const images = [
      new File([new Uint8Array(8 * 1024 * 1024)], 'one.png', { type: 'image/png' }),
      new File([new Uint8Array(8 * 1024 * 1024)], 'two.jpg', { type: 'image/jpeg' }),
      new File(['x'], 'three.webp', { type: 'image/webp' }),
    ];

    fireEvent.change(input, { target: { files: images } });

    expect(await screen.findByText('feedback.imagesTotalLimit')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /feedback.attachImages/ })).toHaveTextContent('2/4');
    expect(screen.getByRole('img', { name: 'one.png' })).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'two.jpg' })).toBeInTheDocument();
  });

  it('rejects unsupported files and files above the per-image limit', async () => {
    const { container } = render(<MessageForm />);
    const input = container.querySelector<HTMLInputElement>('input[type="file"]')!;
    const textFile = new File(['notes'], 'notes.txt', { type: 'text/plain' });
    const oversized = new File([new Uint8Array(8 * 1024 * 1024 + 1)], 'large.png', { type: 'image/png' });

    fireEvent.change(input, { target: { files: [textFile, oversized] } });

    expect(await screen.findByRole('alert')).toHaveTextContent('feedback.imageRejected');
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
  });

  it('takes an image pasted into the message field and leaves text paste to the field', () => {
    render(<MessageForm />);
    const field = screen.getByLabelText('message');
    const image = new File(['png'], 'pasted.png', { type: 'image/png' });
    const imagePaste = new Event('paste', { bubbles: true, cancelable: true });
    Object.defineProperty(imagePaste, 'clipboardData', {
      value: { items: [{ kind: 'file', type: 'image/png', getAsFile: () => image }] },
    });

    fireEvent(field, imagePaste);

    expect(imagePaste.defaultPrevented).toBe(true);
    expect(screen.getByRole('img', { name: 'pasted.png' })).toBeInTheDocument();

    const textPaste = new Event('paste', { bubbles: true, cancelable: true });
    Object.defineProperty(textPaste, 'clipboardData', {
      value: { items: [], getData: () => 'copied text' },
    });
    fireEvent(field, textPaste);
    expect(textPaste.defaultPrevented).toBe(false);
  });

  it('attaches a screenshot dropped onto the message form instead of letting the page open it', async () => {
    render(<MessageForm />);
    const field = screen.getByLabelText('message');
    const image = new File(['png'], 'dropped.png', { type: 'image/png' });
    const drop = dropEvent('drop', [image]);

    fireEvent(field, dropEvent('dragenter', [image]));
    fireEvent(field, drop);

    expect(await screen.findByRole('img', { name: 'dropped.png' })).toBeInTheDocument();
    expect(drop.defaultPrevented).toBe(true);
  });
});
