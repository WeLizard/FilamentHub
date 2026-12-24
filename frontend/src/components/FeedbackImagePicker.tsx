import { useEffect, useRef, useState, type ClipboardEvent, type ReactNode } from 'react';
import { useDropzone, type DropzoneState } from 'react-dropzone';
import { ImagePlus, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';

export const MAX_FEEDBACK_IMAGES = 4;
export const MAX_FEEDBACK_IMAGE_BYTES = 8 * 1024 * 1024;
export const MAX_FEEDBACK_IMAGE_TOTAL_BYTES = 16 * 1024 * 1024;
export const FEEDBACK_IMAGE_ACCEPT = {
  'image/png': ['.png'],
  'image/jpeg': ['.jpg', '.jpeg'],
  'image/webp': ['.webp'],
};

export function FeedbackImagePreview(props: {
  file: File;
  onRemove: () => void;
  disabled?: boolean;
  removeLabel?: string;
}) {
  const { file, onRemove, disabled = false, removeLabel } = props;
  const { t } = useTranslation();
  const imageRef = useRef<HTMLImageElement>(null);

  useEffect(() => {
    const preview = URL.createObjectURL(file);
    if (imageRef.current) imageRef.current.src = preview;
    return () => URL.revokeObjectURL(preview);
  }, [file]);

  return (
    <div className="group relative h-16 w-16 shrink-0 overflow-hidden rounded-lg border border-white/15 bg-black/30">
      <img ref={imageRef} alt={file.name} className="h-full w-full object-cover" />
      <button
        type="button"
        onClick={onRemove}
        disabled={disabled}
        aria-label={removeLabel ?? t('feedback.removeImage', { name: file.name })}
        className="absolute right-0.5 top-0.5 grid h-6 w-6 place-items-center rounded-full bg-black/70 text-gray-200 transition hover:bg-red-500 hover:text-white disabled:opacity-50"
      >
        <X className="h-3.5 w-3.5" />
      </button>
    </div>
  );
}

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

/** Wraps a message form so a screenshot can be dropped or pasted anywhere inside it. */
export function FeedbackImageDropZone({ intake, className = '', children }: {
  intake: FeedbackImageIntake;
  className?: string;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  return (
    <div {...intake.getRootProps({ className: `relative ${className}` })} onPaste={intake.onPaste}>
      <input {...intake.getInputProps()} />
      {children}
      {intake.isDragActive && (
        <div className="pointer-events-none absolute inset-0 z-20 grid place-items-center rounded-xl border-2 border-dashed border-purple-300/70 bg-gray-950/85 px-4 text-center text-sm font-medium text-purple-100">
          {t('feedback.dropImages')}
        </div>
      )}
    </div>
  );
}

/** Attach button; `compact` keeps only the icon for narrow message bars. */
export function FeedbackImageButton({ files, intake, compact = false }: {
  files: File[];
  intake: FeedbackImageIntake;
  compact?: boolean;
}) {
  const { t } = useTranslation();
  const hint = `${t('feedback.imageTypes')} ${t('feedback.imagePasteHint')}`;
  return (
    <button
      type="button"
      onClick={intake.open}
      title={compact ? `${t('feedback.attachImages')}. ${hint}` : undefined}
      aria-label={compact ? t('feedback.attachImages') : undefined}
      disabled={intake.disabled || intake.full}
      className={`inline-flex min-h-10 items-center gap-2 rounded-lg border border-white/15 py-2 text-sm text-gray-200 transition hover:bg-white/10 disabled:cursor-not-allowed disabled:opacity-50 ${
        compact ? 'min-w-10 justify-center px-2.5' : 'px-3'
      }`}
    >
      <ImagePlus className="h-4 w-4" />
      {!compact && t('feedback.attachImages')}
      {files.length > 0 && <span className="text-gray-400">{files.length}/{MAX_FEEDBACK_IMAGES}</span>}
    </button>
  );
}

/** Chosen screenshots and the reason a file was not taken. */
export function FeedbackImageList({ files, intake }: {
  files: File[];
  intake: FeedbackImageIntake;
}) {
  if (!intake.error && files.length === 0) return null;
  return (
    <div className="space-y-2">
      {intake.error && <p role="alert" className="text-xs text-amber-200">{intake.error}</p>}
      {files.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {files.map((file, index) => (
            <FeedbackImagePreview
              key={`${file.name}-${file.lastModified}-${index}`}
              file={file}
              disabled={intake.disabled}
              onRemove={() => intake.remove(file)}
            />
          ))}
        </div>
      )}
    </div>
  );
}
