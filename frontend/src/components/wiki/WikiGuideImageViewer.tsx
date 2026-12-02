import { useState } from 'react';
import { Maximize2, MousePointer2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import { ZoomableImageDialog } from '../ZoomableImageDialog';
import type { WikiGuideImage } from './wikiGuide';

interface WikiGuideImageCanvasProps {
  image: WikiGuideImage;
  onOpen?: () => void;
  activeCallout?: number | null;
  onActiveCalloutChange?: (index: number | null) => void;
}

interface WikiGuideImageViewerProps {
  image: WikiGuideImage | null;
  onClose: () => void;
}

function calloutPosition(x: number, y: number) {
  return {
    horizontal: x < 24 ? 'left-0' : x > 76 ? 'right-0' : 'left-1/2 -translate-x-1/2',
    vertical: y < 28 ? 'top-full mt-2' : 'bottom-full mb-2',
  };
}

export function WikiGuideImageCanvas({
  image,
  onOpen,
  activeCallout = null,
  onActiveCalloutChange,
}: WikiGuideImageCanvasProps) {
  const { t } = useTranslation();

  return (
    <div
      className={`group/image relative overflow-hidden rounded-2xl border border-white/10 bg-black/20 shadow-2xl shadow-black/30 ${onOpen ? 'cursor-zoom-in' : ''}`}
      onClick={onOpen}
    >
      <img
        src={image.src}
        alt={image.alt}
        draggable={false}
        onDragStart={(event) => event.preventDefault()}
        className="block h-auto w-full select-none"
      />
      {image.callouts.map((callout, index) => {
        const position = calloutPosition(callout.x, callout.y);
        const isActive = activeCallout === index;
        return (
          <button
            key={`${callout.x}-${callout.y}-${callout.label}`}
            type="button"
            aria-label={`${index + 1}. ${callout.label}`}
            data-active={isActive ? 'true' : undefined}
            className="group absolute z-10 -translate-x-1/2 -translate-y-1/2 cursor-help"
            style={{ left: `${callout.x}%`, top: `${callout.y}%` }}
            onClick={(event) => event.stopPropagation()}
            onMouseEnter={() => onActiveCalloutChange?.(index)}
            onMouseLeave={() => onActiveCalloutChange?.(null)}
            onFocus={() => onActiveCalloutChange?.(index)}
            onBlur={() => onActiveCalloutChange?.(null)}
          >
            <span className={`relative flex h-7 w-7 items-center justify-center rounded-full border-2 text-[11px] font-black shadow-[0_0_0_5px_rgba(34,211,238,0.24),0_0_24px_rgba(34,211,238,0.55),0_10px_28px_rgba(0,0,0,0.45)] transition-all md:h-8 md:w-8 md:text-xs ${isActive ? 'border-cyan-100/75 bg-cyan-400/10 text-transparent shadow-[0_0_0_3px_rgba(34,211,238,0.12),0_0_18px_rgba(34,211,238,0.32)]' : 'border-white bg-cyan-400/95 text-slate-950 group-hover:border-cyan-100/75 group-hover:bg-cyan-400/10 group-hover:text-transparent group-hover:shadow-[0_0_0_3px_rgba(34,211,238,0.12),0_0_18px_rgba(34,211,238,0.32)] group-focus-visible:border-cyan-100/75 group-focus-visible:bg-cyan-400/10 group-focus-visible:text-transparent group-focus-visible:shadow-[0_0_0_3px_rgba(34,211,238,0.12),0_0_18px_rgba(34,211,238,0.32)]'}`}>
              <span className={`transition-opacity ${isActive ? 'opacity-0' : 'group-hover:opacity-0 group-focus-visible:opacity-0'}`}>{index + 1}</span>
              <MousePointer2 className={`absolute -bottom-2 -right-2 h-4 w-4 fill-slate-950 text-white drop-shadow-md transition-opacity ${isActive ? 'opacity-0' : 'group-hover:opacity-0 group-focus-visible:opacity-0'}`} />
            </span>
            <span className={`pointer-events-none absolute ${position.horizontal} ${position.vertical} w-max max-w-64 rounded-xl border border-cyan-200/25 bg-slate-950/95 px-3 py-2 text-left text-xs font-semibold leading-5 text-white shadow-xl shadow-black/40 backdrop-blur-sm transition ${isActive ? 'visible opacity-100' : 'invisible opacity-0 group-hover:visible group-hover:opacity-100 group-focus-visible:visible group-focus-visible:opacity-100'}`}>
              {callout.label}
            </span>
          </button>
        );
      })}
      {onOpen && (
        <button
          type="button"
          onClick={(event) => {
            event.stopPropagation();
            onOpen();
          }}
          className="pointer-events-none absolute right-3 top-3 inline-flex translate-y-1 items-center gap-2 rounded-xl border border-white/15 bg-slate-950/80 px-3 py-2 text-xs font-semibold text-white opacity-0 shadow-lg backdrop-blur-md transition hover:bg-slate-900 focus-visible:translate-y-0 focus-visible:opacity-100 group-hover/image:pointer-events-auto group-hover/image:translate-y-0 group-hover/image:opacity-100 group-focus-within/image:pointer-events-auto group-focus-within/image:translate-y-0 group-focus-within/image:opacity-100"
        >
          <Maximize2 className="h-4 w-4" />
          <span className="hidden sm:inline">{t('wikiGuide.openImage')}</span>
        </button>
      )}
    </div>
  );
}

export function WikiGuideCalloutLegend({
  image,
  activeCallout = null,
  onActiveCalloutChange,
}: {
  image: WikiGuideImage;
  activeCallout?: number | null;
  onActiveCalloutChange?: (index: number | null) => void;
}) {
  if (image.callouts.length === 0) return null;

  return (
    <ol className="mt-3 grid gap-2 sm:grid-cols-2">
      {image.callouts.map((callout, index) => {
        const isActive = activeCallout === index;
        return (
        <li
          key={`${callout.x}-${callout.y}-${callout.label}`}
          data-active={isActive ? 'true' : undefined}
          tabIndex={0}
          onMouseEnter={() => onActiveCalloutChange?.(index)}
          onMouseLeave={() => onActiveCalloutChange?.(null)}
          onFocus={() => onActiveCalloutChange?.(index)}
          onBlur={() => onActiveCalloutChange?.(null)}
          className={`flex cursor-default items-start gap-2 rounded-xl border px-3 py-2.5 text-xs leading-5 transition ${isActive ? 'border-cyan-300/30 bg-cyan-300/[0.1] text-white shadow-[0_0_18px_rgba(34,211,238,0.08)]' : 'border-cyan-300/10 bg-cyan-300/[0.045] text-slate-300 hover:border-cyan-300/25 hover:bg-cyan-300/[0.08]'}`}
        >
          <span className={`mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[10px] font-bold ring-1 transition ${isActive ? 'bg-cyan-300 text-slate-950 ring-cyan-100/60' : 'bg-cyan-400/15 text-cyan-200 ring-cyan-300/20'}`}>
            {index + 1}
          </span>
          <span>{callout.label}</span>
        </li>
        );
      })}
    </ol>
  );
}

export function WikiGuideImageViewer({ image, onClose }: WikiGuideImageViewerProps) {
  if (!image) return null;
  // A key per picture starts each one at 100 % with no callout highlighted.
  return <WikiGuideImageDialog key={image.src} image={image} onClose={onClose} />;
}

function WikiGuideImageDialog({ image, onClose }: { image: WikiGuideImage; onClose: () => void }) {
  const { t } = useTranslation();
  const [activeCallout, setActiveCallout] = useState<number | null>(null);

  return (
    <ZoomableImageDialog
      label={t('wikiGuide.imageViewer')}
      title={image.alt}
      onClose={onClose}
      footer={image.callouts.length > 0 && (
        <footer className="scrollbar-contained max-h-36 shrink-0 overflow-y-auto border-t border-white/10 bg-[#0b1524] px-3 pb-3 sm:px-5">
          <WikiGuideCalloutLegend image={image} activeCallout={activeCallout} onActiveCalloutChange={setActiveCallout} />
        </footer>
      )}
    >
      <WikiGuideImageCanvas image={image} activeCallout={activeCallout} onActiveCalloutChange={setActiveCallout} />
    </ZoomableImageDialog>
  );
}
