import { useEffect, useRef, useState } from 'react';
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

export function FeedbackImagePicker({ files, onChange, disabled = false, compact = false }: {
  files: File[];
  onChange: (files: File[]) => void;
  disabled?: boolean;
  compact?: boolean;
}) {
  const { t } = useTranslation();
  const inputRef = useRef<HTMLInputElement>(null);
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

  return (
    <div
      className="space-y-2"
      onPaste={(event) => {
        const pastedImages = Array.from(event.clipboardData.items)
          .filter((item) => item.kind === 'file' && item.type in FEEDBACK_IMAGE_ACCEPT)
          .map((item) => item.getAsFile())
          .filter((file): file is File => file !== null);
        if (!pastedImages.length) return;
        event.preventDefault();
        addFiles(pastedImages);
      }}
    >
      <input
        ref={inputRef}
        type="file"
        accept={Object.keys(FEEDBACK_IMAGE_ACCEPT).join(',')}
        multiple
        disabled={disabled || files.length >= MAX_FEEDBACK_IMAGES}
        onChange={(event) => {
          addFiles(Array.from(event.currentTarget.files ?? []));
          event.currentTarget.value = '';
        }}
        className="sr-only"
        tabIndex={-1}
        aria-hidden="true"
      />
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={() => inputRef.current?.click()}
          title={compact ? `${t('feedback.imageTypes')} ${t('feedback.imagePasteHint')}` : undefined}
          disabled={disabled || files.length >= MAX_FEEDBACK_IMAGES}
          className="inline-flex min-h-10 items-center gap-2 rounded-lg border border-white/15 px-3 py-2 text-sm text-gray-200 transition hover:bg-white/10 disabled:cursor-not-allowed disabled:opacity-50"
        >
          <ImagePlus className="h-4 w-4" />
          {t('feedback.attachImages')}
          {files.length > 0 && <span className="text-gray-400">{files.length}/{MAX_FEEDBACK_IMAGES}</span>}
        </button>
        {!compact && (
          <>
            <span className="text-xs text-gray-500">{t('feedback.imageTypes')}</span>
            <span className="text-xs text-gray-500">{t('feedback.imagePasteHint')}</span>
          </>
        )}
      </div>
      {error && <p role="alert" className="text-xs text-amber-200">{error}</p>}
      {files.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {files.map((file, index) => (
            <FeedbackImagePreview
              key={`${file.name}-${file.lastModified}-${index}`}
              file={file}
              disabled={disabled}
              onRemove={() => onChange(files.filter((item) => item !== file))}
            />
          ))}
        </div>
      )}
    </div>
  );
}
