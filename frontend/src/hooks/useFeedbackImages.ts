import { useState, type ClipboardEvent } from 'react';
import { useDropzone, type DropzoneState } from 'react-dropzone';
import { useTranslation } from 'react-i18next';

export const MAX_FEEDBACK_IMAGES = 4;
export const MAX_FEEDBACK_IMAGE_BYTES = 8 * 1024 * 1024;
export const MAX_FEEDBACK_IMAGE_TOTAL_BYTES = 16 * 1024 * 1024;
export const FEEDBACK_IMAGE_ACCEPT = {
  'image/png': ['.png'],
  'image/jpeg': ['.jpg', '.jpeg'],
  'image/webp': ['.webp'],
};

/** Everything a message form needs to take screenshots: file dialog, paste and drop. */
export interface FeedbackImageIntake {
  full: boolean;
  disabled: boolean;
  error: string | null;
  clearError: () => void;
  remove: (file: File) => void;
  open: () => void;
  onPaste: (event: ClipboardEvent<HTMLElement>) => void;
  isDragActive: boolean;
  getRootProps: DropzoneState['getRootProps'];
  getInputProps: DropzoneState['getInputProps'];
}

/** One set of limits and messages for every place a feedback image can be attached. */
export function useFeedbackImages(
  files: File[],
  onChange: (files: File[]) => void,
  disabled = false,
): FeedbackImageIntake {
  const { t } = useTranslation();
  const [error, setError] = useState<string | null>(null);

  const addFiles = (selected: File[]) => {
    const accepted = selected.filter(
      (file) => file.type in FEEDBACK_IMAGE_ACCEPT && file.size <= MAX_FEEDBACK_IMAGE_BYTES,
    );
    const rejected = accepted.length !== selected.length;
    const available = Math.max(0, MAX_FEEDBACK_IMAGES - files.length);
    const remainingBytes = MAX_FEEDBACK_IMAGE_TOTAL_BYTES - files.reduce((total, file) => total + file.size, 0);
    const nextFiles: File[] = [];
    let nextBytes = 0;
    for (const file of accepted.slice(0, available)) {
      if (nextBytes + file.size > remainingBytes) continue;
      nextFiles.push(file);
      nextBytes += file.size;
    }
    if (rejected) setError(t('feedback.imageRejected'));
    else if (accepted.length > available) setError(t('feedback.imagesLimit', { count: MAX_FEEDBACK_IMAGES }));
    else if (nextFiles.length < accepted.length) setError(t('feedback.imagesTotalLimit'));
    else setError(null);
    if (nextFiles.length) onChange([...files, ...nextFiles]);
  };

  const { getRootProps, getInputProps, isDragActive, open } = useDropzone({
    accept: FEEDBACK_IMAGE_ACCEPT,
    maxSize: MAX_FEEDBACK_IMAGE_BYTES,
    multiple: true,
    noClick: true,
    noKeyboard: true,
    // `onPaste` below takes pasted images: text copied with its own picture stays text.
    noPaste: true,
    disabled,
    // Rejected files go through the same check so the reason is always shown.
    onDrop: (accepted, rejections) => addFiles([...accepted, ...rejections.map(({ file }) => file)]),
  });

  return {
    full: files.length >= MAX_FEEDBACK_IMAGES,
    disabled,
    error,
    clearError: () => setError(null),
    remove: (file) => onChange(files.filter((item) => item !== file)),
    open,
    onPaste: (event) => {
      if (disabled) return;
      const clipboard = event.clipboardData;
      // Text copied from an office document also carries a picture of itself.
      if (clipboard.getData?.('text/plain')) return;
      const pasted = clipboard.files?.length
        ? Array.from(clipboard.files)
        : Array.from(clipboard.items ?? [])
          .filter((item) => item.kind === 'file')
          .map((item) => item.getAsFile())
          .filter((file): file is File => file !== null);
      if (!pasted.length) return;
      event.preventDefault();
      addFiles(pasted);
    },
    isDragActive,
    getRootProps,
    getInputProps,
  };
}
