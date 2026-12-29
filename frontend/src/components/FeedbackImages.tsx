import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useProtectedImage } from './ProtectedImage';
import { ProtectedImageError } from './ProtectedImageError';
import type { FeedbackAttachment } from '../types/api';
import { ZoomableImageDialog } from './ZoomableImageDialog';

function FeedbackImageThumb({
  attachment,
}: {
  attachment: FeedbackAttachment;
}) {
  const { t } = useTranslation();
  const image = useProtectedImage(attachment.url);
  // Remembering which picture was opened closes the viewer when it reloads.
  const [openedUrl, setOpenedUrl] = useState<string | null>(null);
  if (image.status === 'error') return <ProtectedImageError onRetry={image.retry} />;
  const objectUrl = image.objectUrl;

  return (
    <>
      <button
        type="button"
        onClick={() => setOpenedUrl(image.objectUrl ?? null)}
        disabled={image.status !== 'ready'}
        aria-label={t('feedbackImages.open')}
        className="block cursor-zoom-in overflow-hidden rounded-lg border border-white/10 bg-black/20 transition hover:border-white/30 focus:outline-none focus:ring-2 focus:ring-purple-500"
        style={{ aspectRatio: `${attachment.width} / ${attachment.height}` }}
      >
        {objectUrl ? (
          <img key={objectUrl} src={objectUrl} alt="" onLoad={image.onLoad} onError={image.onError} aria-busy={image.status === 'loading'} className="h-full max-h-40 w-auto max-w-[16rem] object-contain" />
        ) : (
          <span className="block h-24 w-32 animate-pulse bg-white/5" />
        )}
      </button>
      {image.status === 'ready' && objectUrl && openedUrl === objectUrl && (
        <ZoomableImageDialog
          label={t('feedbackImages.viewer')}
          title={t('feedbackImages.viewer')}
          // Fit the whole screenshot at 100 % and never stretch a small one.
          baseWidth={`min(100%, ${attachment.width}px, (96vh - 7rem) * ${(attachment.width / attachment.height).toFixed(4)})`}
          onClose={() => setOpenedUrl(null)}
        >
          <img
            src={objectUrl}
            alt=""
            draggable={false}
            onDragStart={(event) => event.preventDefault()}
            className="block h-auto w-full select-none rounded-lg"
          />
        </ZoomableImageDialog>
      )}
    </>
  );
}

export function FeedbackImages({ attachments }: { attachments?: FeedbackAttachment[] }) {
  if (!attachments?.length) return null;
  return (
    <div className="mt-2 flex flex-wrap gap-2">
      {attachments.map((attachment) => (
        <FeedbackImageThumb key={attachment.public_id} attachment={attachment} />
      ))}
    </div>
  );
}
