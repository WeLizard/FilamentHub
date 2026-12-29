/** Простая система toast-уведомлений для FilamentHub */

export type ToastType = 'success' | 'error' | 'warning' | 'info';

export interface Toast {
  id: string;
  message: string;
  type: ToastType;
  duration?: number;
  replaceKey?: string;
  action?: {
    label: string;
    onClick: () => void;
  };
  /** Turns an error icon into a "report this problem" control. */
  onReport?: () => void;
}

let toastIdCounter = 0;
const toasts: Toast[] = [];
const listeners = new Set<() => void>();
let snapshot: readonly Toast[] = [];

export function subscribeToToasts(listener: () => void) {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

export const getToasts = () => snapshot;

// Логирование (включается в режиме разработчика)
const isDeveloperMode = () => {
  try {
    return localStorage.getItem('developerMode') === 'true' ||
           (typeof window !== 'undefined' && window.filamenthub?.developerMode);
  } catch {
    return false;
  }
};

const logToast = (action: string, message: string, type: string) => {
  if (isDeveloperMode()) {
    const timestamp = new Date().toISOString().split('T')[1].slice(0, 12);
    console.log(`[Toast ${timestamp}] ${action}: type=${type}, msg="${message.slice(0, 50)}..."`);
  }
};

const notifyListeners = () => {
  snapshot = [...toasts];
  listeners.forEach((listener) => listener());
};

export const toast = {
  show: (
    message: string,
    type: ToastType = 'info',
    duration?: number,
    replaceKey?: string,
    action?: Toast['action'],
    onReport?: Toast['onReport'],
  ) => {
    // One toast per channel, and an unkeyed one is its own channel: a repeated
    // failure is shown again for every attempt without piling up on the screen.
    const channel = replaceKey ?? `${type}:${message}`;
    for (let i = toasts.length - 1; i >= 0; i--) {
      if (toasts[i].replaceKey === channel) toasts.splice(i, 1);
    }
    logToast('SHOW', message, type);

    const id = `toast-${++toastIdCounter}`;
    const toastItem: Toast = { id, message, type, duration, replaceKey: channel, action, onReport };
    toasts.push(toastItem);
    notifyListeners();
    return id;
  },
  success: (message: string, duration?: number, replaceKey?: string, action?: Toast['action']) => (
    toast.show(message, 'success', duration, replaceKey, action)
  ),
  error: (message: string, duration?: number, replaceKey?: string) => toast.show(message, 'error', duration, replaceKey),
  warning: (message: string, duration?: number, replaceKey?: string) => toast.show(message, 'warning', duration, replaceKey),
  info: (message: string, duration?: number, replaceKey?: string) => toast.show(message, 'info', duration, replaceKey),
  remove: (id: string) => {
    const index = toasts.findIndex((t) => t.id === id);
    if (index !== -1) {
      toasts.splice(index, 1);
      notifyListeners();
    }
  },
  clear: () => {
    toasts.length = 0;
    notifyListeners();
  },
};
