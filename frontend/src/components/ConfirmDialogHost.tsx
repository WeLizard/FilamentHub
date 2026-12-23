/** Confirmation asked from an event handler: `if (await askConfirmation({ message })) …`. */

import { useEffect, useState } from 'react';

import { ConfirmModal } from './ConfirmModal';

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

function settle(answer: string | null): void {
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

export function ConfirmDialogHost() {
  const [request, setRequest] = useState<PendingRequest | null>(pending);
  const [text, setText] = useState('');

  useEffect(() => {
    notify = () => {
      setText('');
      setRequest(pending);
    };
    return () => {
      notify = null;
      settle(null);
    };
  }, []);

  if (!request) return null;
  const answer = text.trim();
  return (
    <ConfirmModal
      isOpen
      title={request.title}
      message={request.message}
      confirmText={request.confirmText}
      variant={request.variant}
      confirmDisabled={request.textLabel !== undefined && answer === ''}
      onConfirm={() => settle(answer)}
      onClose={() => settle(null)}
    >
      {request.textLabel !== undefined && (
        <label className="mb-6 block">
          <span className="mb-1.5 block text-sm font-medium text-gray-200">{request.textLabel}</span>
          <textarea
            data-modal-initial-focus=""
            value={text}
            onChange={(event) => setText(event.target.value)}
            rows={3}
            className="w-full rounded-xl border border-white/20 bg-white/10 px-3 py-2 text-sm text-white outline-none transition focus:border-purple-400/50 focus:ring-2 focus:ring-purple-500/25"
          />
        </label>
      )}
    </ConfirmModal>
  );
}
