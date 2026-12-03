import { useState, type ImgHTMLAttributes, type ReactNode, type SyntheticEvent } from 'react';

type BrandLogoFrameSize = 'cabinet' | 'hero' | 'preview' | 'settings' | 'thumbnail';

interface BrandLogoFrameProps {
  src?: string | null;
  preparedSrc?: string | null;
  preparedBackgroundColor?: string | null;
  alt: string;
  backgroundColor?: string | null;
  size?: BrandLogoFrameSize;
  fallback?: ReactNode;
  fallbackBackgroundClassName?: string;
  position?: 'relative' | 'absolute';
  className?: string;
  loading?: 'eager' | 'lazy';
  referrerPolicy?: ImgHTMLAttributes<HTMLImageElement>['referrerPolicy'];
  onError?: (event: SyntheticEvent<HTMLImageElement>) => void;
}

const frameSizeClasses: Record<BrandLogoFrameSize, string> = {
  cabinet: 'h-12 w-32 p-2 md:h-14 md:w-40',
  hero: 'h-24 w-56 p-3 sm:w-72',
  preview: 'h-16 w-36 p-2',
  settings: 'h-28 w-48 p-3',
  thumbnail: 'h-12 w-32 p-2',
};

const positionClasses = {
  relative: 'relative',
  absolute: 'absolute',
} as const;

export function BrandLogoFrame(props: BrandLogoFrameProps) {
  return <LogoImage key={JSON.stringify([props.src, props.preparedSrc])} {...props} />;
}

function LogoImage({
  src,
  preparedSrc,
  preparedBackgroundColor,
  alt,
  backgroundColor,
  size = 'preview',
  fallback,
  fallbackBackgroundClassName = 'bg-white/10',
  position = 'relative',
  className = '',
  loading = size === 'hero' || size === 'cabinet' ? 'eager' : 'lazy',
  referrerPolicy,
  onError,
}: BrandLogoFrameProps) {
  const [failedDisplay, setFailedDisplay] = useState(false);
  const [failedSource, setFailedSource] = useState(false);
  const usePrepared = Boolean(preparedSrc && !failedDisplay);
  const displayedSrc = usePrepared ? preparedSrc : (!failedSource ? src : null);
  const displayedBg = backgroundColor || (usePrepared ? preparedBackgroundColor : null);

  const handleError = (event: SyntheticEvent<HTMLImageElement>) => {
    if (usePrepared && src && src !== preparedSrc) {
      setFailedDisplay(true);
      return;
    }
    setFailedDisplay(true);
    setFailedSource(true);
    onError?.(event);
  };

  return (
    <div
      className={`${positionClasses[position]} inline-flex box-border max-w-full shrink-0 items-center justify-center overflow-hidden rounded-md ${frameSizeClasses[size]} ${
        displayedSrc ? 'bg-white/10' : fallbackBackgroundClassName
      } ${className}`}
      style={displayedSrc && displayedBg ? { backgroundColor: displayedBg } : undefined}
      data-brand-logo-frame
    >
      {displayedSrc ? (
        <img
          key={displayedSrc}
          src={displayedSrc}
          alt={alt}
          loading={loading}
          decoding="async"
          referrerPolicy={referrerPolicy}
          fetchPriority={size === 'hero' ? 'high' : undefined}
          className="block h-full w-full object-contain"
          onError={handleError}
        />
      ) : (
        <span className="flex items-center justify-center">{fallback}</span>
      )}
    </div>
  );
}
