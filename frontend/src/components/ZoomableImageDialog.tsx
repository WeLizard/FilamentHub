import { useEffect, useRef, useState, type ReactNode } from 'react';
import { RotateCcw, X, ZoomIn, ZoomOut } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import { ModalOverlay } from './ModalOverlay';

const MIN_ZOOM = 1;
const MAX_ZOOM = 3;
const ZOOM_STEP = 0.25;
const WHEEL_ZOOM_SENSITIVITY = 0.002;

interface PointerPosition {
  x: number;
  y: number;
}

interface DragState {
  pointerId: number;
  startX: number;
  startY: number;
  scrollLeft: number;
  scrollTop: number;
}

interface PinchState {
  pointerIds: [number, number];
  startDistance: number;
  startZoom: number;
  imageX: number;
  imageY: number;
}

function pointerDistance(first: PointerPosition, second: PointerPosition) {
  return Math.hypot(second.x - first.x, second.y - first.y);
}

function pointerMidpoint(first: PointerPosition, second: PointerPosition) {
  return {
    x: (first.x + second.x) / 2,
    y: (first.y + second.y) / 2,
  };
}

interface ZoomableImageDialogProps {
  /** Accessible name of the dialog. */
  label: string;
  /** Text shown in the header next to the zoom level. */
  title: string;
  /** Width of the picture at 100 %, as a CSS length. Defaults to the full dialog width. */
  baseWidth?: string;
  onClose: () => void;
  /** The picture itself; it must fill the width it is given. */
  children: ReactNode;
  footer?: ReactNode;
}

/**
 * Full-screen picture viewer: zoom with buttons, Alt + wheel, double click or a pinch,
 * then drag to move. Give it a `key` per picture so each one opens at 100 %.
 */
export function ZoomableImageDialog({
  label,
  title,
  baseWidth = '100%',
  onClose,
  children,
  footer,
}: ZoomableImageDialogProps) {
  const { t } = useTranslation();
  const [zoom, setZoom] = useState(MIN_ZOOM);
  const [isDragging, setIsDragging] = useState(false);
  const scrollAreaRef = useRef<HTMLDivElement>(null);
  const dragStateRef = useRef<DragState | null>(null);
  const pinchStateRef = useRef<PinchState | null>(null);
  const activePointersRef = useRef(new Map<number, PointerPosition>());
  const zoomRef = useRef(MIN_ZOOM);
  const scrollFrameRef = useRef<number | null>(null);

  useEffect(() => () => {
    if (scrollFrameRef.current !== null) window.cancelAnimationFrame(scrollFrameRef.current);
  }, []);

  const setZoomAroundImagePoint = (
    nextZoom: number,
    imageX: number,
    imageY: number,
    clientX: number,
    clientY: number,
  ) => {
    const clampedZoom = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, nextZoom));
    const scrollArea = scrollAreaRef.current;
    if (!scrollArea) {
      zoomRef.current = clampedZoom;
      setZoom(clampedZoom);
      return;
    }

    const bounds = scrollArea.getBoundingClientRect();
    const viewportX = clientX - bounds.left;
    const viewportY = clientY - bounds.top;

    if (clampedZoom !== zoomRef.current) {
      zoomRef.current = clampedZoom;
      setZoom(clampedZoom);
    }
    if (scrollFrameRef.current !== null) {
      window.cancelAnimationFrame(scrollFrameRef.current);
    }
    scrollFrameRef.current = window.requestAnimationFrame(() => {
      scrollArea.scrollLeft = imageX * clampedZoom - viewportX;
      scrollArea.scrollTop = imageY * clampedZoom - viewportY;
      scrollFrameRef.current = null;
    });
  };

  const setClampedZoom = (nextZoom: number, clientX?: number, clientY?: number) => {
    const currentZoom = zoomRef.current;
    const clampedZoom = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, nextZoom));
    if (clampedZoom === currentZoom) return;

    const scrollArea = scrollAreaRef.current;
    if (!scrollArea) {
      zoomRef.current = clampedZoom;
      setZoom(clampedZoom);
      return;
    }

    const bounds = scrollArea.getBoundingClientRect();
    const pointerX = clientX === undefined ? bounds.left + bounds.width / 2 : clientX;
    const pointerY = clientY === undefined ? bounds.top + bounds.height / 2 : clientY;
    const viewportX = pointerX - bounds.left;
    const viewportY = pointerY - bounds.top;
    const imageX = (scrollArea.scrollLeft + viewportX) / currentZoom;
    const imageY = (scrollArea.scrollTop + viewportY) / currentZoom;

    setZoomAroundImagePoint(clampedZoom, imageX, imageY, pointerX, pointerY);
  };

  const startPinch = (scrollArea: HTMLDivElement) => {
    const entries = Array.from(activePointersRef.current.entries());
    if (entries.length < 2) return false;

    const [[firstId, first], [secondId, second]] = entries;
    const midpoint = pointerMidpoint(first, second);
    const bounds = scrollArea.getBoundingClientRect();
    const currentZoom = zoomRef.current;
    pinchStateRef.current = {
      pointerIds: [firstId, secondId],
      startDistance: Math.max(pointerDistance(first, second), 1),
      startZoom: currentZoom,
      imageX: (scrollArea.scrollLeft + midpoint.x - bounds.left) / currentZoom,
      imageY: (scrollArea.scrollTop + midpoint.y - bounds.top) / currentZoom,
    };
    dragStateRef.current = null;
    setIsDragging(true);
    return true;
  };

  const stopPointer = (event: React.PointerEvent<HTMLDivElement>) => {
    activePointersRef.current.delete(event.pointerId);
    const pinchEnded = pinchStateRef.current?.pointerIds.includes(event.pointerId) ?? false;
    if (pinchEnded) {
      pinchStateRef.current = null;
    }
    if (dragStateRef.current?.pointerId === event.pointerId) {
      dragStateRef.current = null;
    }
    if (event.currentTarget.hasPointerCapture?.(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
    if (pinchEnded || activePointersRef.current.size === 0 || zoomRef.current <= MIN_ZOOM) {
      setIsDragging(false);
    }
  };

  return (
    <ModalOverlay onClose={onClose} className="bg-[#030712]/90" contentClassName="min-h-full flex items-center justify-center p-2 sm:p-4">
      <section role="dialog" aria-modal="true" aria-label={label} className="flex max-h-[96vh] w-full max-w-[96rem] flex-col overflow-hidden rounded-2xl border border-white/15 bg-[#07111f] shadow-2xl shadow-black/60">
        <header className="flex shrink-0 items-center justify-between gap-3 border-b border-white/10 bg-[#0b1524]/95 px-3 py-3 backdrop-blur-xl sm:px-5">
          <div className="min-w-0">
            <p className="truncate text-sm font-semibold text-white">{title}</p>
            <p className="mt-0.5 max-w-3xl text-[11px] leading-4 text-slate-500 sm:text-xs">{Math.round(zoom * 100)}% · {t('imageViewer.hint')}</p>
          </div>
          <div className="flex shrink-0 items-center gap-1.5">
            <button type="button" onClick={() => setClampedZoom(zoom - ZOOM_STEP)} disabled={zoom <= MIN_ZOOM} aria-label={t('imageViewer.zoomOut')} className="rounded-lg border border-white/10 bg-white/5 p-2 text-slate-300 transition hover:bg-white/10 hover:text-white disabled:opacity-30">
              <ZoomOut className="h-4 w-4" />
            </button>
            <button type="button" onClick={() => setClampedZoom(zoom + ZOOM_STEP)} disabled={zoom >= MAX_ZOOM} aria-label={t('imageViewer.zoomIn')} className="rounded-lg border border-white/10 bg-white/5 p-2 text-slate-300 transition hover:bg-white/10 hover:text-white disabled:opacity-30">
              <ZoomIn className="h-4 w-4" />
            </button>
            <button type="button" onClick={() => setClampedZoom(MIN_ZOOM)} disabled={zoom === MIN_ZOOM} aria-label={t('imageViewer.resetZoom')} className="rounded-lg border border-white/10 bg-white/5 p-2 text-slate-300 transition hover:bg-white/10 hover:text-white disabled:opacity-30">
              <RotateCcw className="h-4 w-4" />
            </button>
            <button type="button" onClick={onClose} aria-label={t('imageViewer.close')} className="ml-1 rounded-lg border border-white/10 bg-white/5 p-2 text-slate-300 transition hover:bg-red-500/15 hover:text-red-200">
              <X className="h-4 w-4" />
            </button>
          </div>
        </header>

        <div
          ref={scrollAreaRef}
          data-testid="zoomable-image-scroll-area"
          className={`scrollbar-contained min-h-0 flex-1 overflow-auto bg-black/35 p-2 sm:p-4 ${zoom > MIN_ZOOM ? (isDragging ? 'cursor-grabbing select-none' : 'cursor-grab') : ''}`}
          style={{ touchAction: 'none', overscrollBehavior: 'contain' }}
          onWheel={(event) => {
            if (!event.altKey) return;
            event.preventDefault();
            setClampedZoom(
              zoomRef.current * Math.exp(-event.deltaY * WHEEL_ZOOM_SENSITIVITY),
              event.clientX,
              event.clientY,
            );
          }}
          onPointerDown={(event) => {
            if (event.button !== 0 || (event.target as HTMLElement).closest('button')) return;
            activePointersRef.current.set(event.pointerId, { x: event.clientX, y: event.clientY });
            event.currentTarget.setPointerCapture?.(event.pointerId);
            if (startPinch(event.currentTarget)) return;
            if (zoomRef.current <= MIN_ZOOM) return;
            dragStateRef.current = {
              pointerId: event.pointerId,
              startX: event.clientX,
              startY: event.clientY,
              scrollLeft: event.currentTarget.scrollLeft,
              scrollTop: event.currentTarget.scrollTop,
            };
            setIsDragging(true);
            event.preventDefault();
          }}
          onPointerMove={(event) => {
            if (activePointersRef.current.has(event.pointerId)) {
              activePointersRef.current.set(event.pointerId, { x: event.clientX, y: event.clientY });
            }
            const pinchState = pinchStateRef.current;
            if (pinchState) {
              const first = activePointersRef.current.get(pinchState.pointerIds[0]);
              const second = activePointersRef.current.get(pinchState.pointerIds[1]);
              if (!first || !second) return;
              event.preventDefault();
              const midpoint = pointerMidpoint(first, second);
              const nextZoom = pinchState.startZoom
                * (pointerDistance(first, second) / pinchState.startDistance);
              setZoomAroundImagePoint(
                nextZoom,
                pinchState.imageX,
                pinchState.imageY,
                midpoint.x,
                midpoint.y,
              );
              return;
            }
            const dragState = dragStateRef.current;
            if (!dragState || dragState.pointerId !== event.pointerId) return;
            event.preventDefault();
            event.currentTarget.scrollLeft = dragState.scrollLeft - (event.clientX - dragState.startX);
            event.currentTarget.scrollTop = dragState.scrollTop - (event.clientY - dragState.startY);
          }}
          onPointerUp={stopPointer}
          onPointerCancel={stopPointer}
        >
          <div
            className="mx-auto transition-[width] duration-150"
            style={{ width: `calc(${baseWidth} * ${zoom})` }}
            onDoubleClick={(event) => setClampedZoom(zoomRef.current === MIN_ZOOM ? 2 : MIN_ZOOM, event.clientX, event.clientY)}
          >
            {children}
          </div>
        </div>

        {footer}
      </section>
    </ModalOverlay>
  );
}
