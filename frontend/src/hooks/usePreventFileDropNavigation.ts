import { useEffect } from 'react';

function carriesFiles(event: DragEvent): boolean {
  return Array.from(event.dataTransfer?.types ?? []).includes('Files');
}

function isNativeFileField(target: EventTarget | null): boolean {
  return target instanceof HTMLInputElement && target.type === 'file';
}

/**
 * A file dropped outside a drop area makes the browser open it in place of the
 * app. Inside OrcaSlicer there is no way back from that page, so such a drop is
 * refused. Drop areas keep working: they have already handled the event when it
 * reaches the window.
 */
export function usePreventFileDropNavigation(): void {
  useEffect(() => {
    const refuseDrag = (event: DragEvent) => {
      if (event.defaultPrevented || !carriesFiles(event) || isNativeFileField(event.target)) return;
      event.preventDefault();
      if (event.dataTransfer) event.dataTransfer.dropEffect = 'none';
    };
    const refuseDrop = (event: DragEvent) => {
      if (event.defaultPrevented || !carriesFiles(event) || isNativeFileField(event.target)) return;
      event.preventDefault();
    };
    window.addEventListener('dragover', refuseDrag);
    window.addEventListener('drop', refuseDrop);
    return () => {
      window.removeEventListener('dragover', refuseDrag);
      window.removeEventListener('drop', refuseDrop);
    };
  }, []);
}
