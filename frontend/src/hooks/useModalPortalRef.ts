import { createContext, useCallback, useContext, useRef, type RefObject } from 'react';

type RegisterPortal = (root: HTMLElement) => () => void;

export const ModalPortalContext = createContext<RegisterPortal | null>(null);

export function useModalPortalRef<T extends HTMLElement>(
  forwardedRef?: RefObject<T | null>,
): (element: T | null) => void {
  const register = useContext(ModalPortalContext);
  const release = useRef<(() => void) | null>(null);
  return useCallback((element: T | null) => {
    release.current?.();
    release.current = null;
    if (forwardedRef) forwardedRef.current = element;
    if (register && element) release.current = register(element);
  }, [forwardedRef, register]);
}
