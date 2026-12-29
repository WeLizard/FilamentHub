/** Confirmation asked from an event handler: `if (await askConfirmation({ message })) …`. */

interface ConfirmationRequest {
  message: string;
  title?: string;
  confirmText?: string;
  variant?: 'danger' | 'warning' | 'info' | 'success';
  /** Asks for a text as well; the confirmation stays closed until it is filled in. */
  textLabel?: string;
}

interface PendingRequest extends ConfirmationRequest {
  settle: (answer: string | null) => void;
}

let pending: PendingRequest | null = null;
let notify: (() => void) | null = null;

function ask(request: ConfirmationRequest): Promise<string | null> {
  pending?.settle(null);
  return new Promise((resolve) => {
    pending = { ...request, settle: resolve };
    notify?.();
  });
}

export function settleConfirmation(answer: string | null): void {
  const request = pending;
  pending = null;
  notify?.();
  request?.settle(answer);
}

/** Resolves to true only when the person confirmed. */
export async function askConfirmation(request: Omit<ConfirmationRequest, 'textLabel'>): Promise<boolean> {
  return (await ask(request)) !== null;
}

/** Resolves to the trimmed text, or null when the person changed their mind. */
export function askForText(request: ConfirmationRequest & { textLabel: string }): Promise<string | null> {
  return ask(request);
}

export const currentConfirmation = () => pending;

export function subscribeToConfirmations(listener: () => void) {
  notify = listener;
  return () => {
    notify = null;
    settleConfirmation(null);
  };
}
