import { useEffect, useState } from 'react';

import { ConfirmModal } from './ConfirmModal';
import { currentConfirmation, settleConfirmation, subscribeToConfirmations } from '../utils/confirmation';

export function ConfirmDialogHost() {
  const [request, setRequest] = useState(currentConfirmation);
  const [text, setText] = useState('');

  useEffect(() => subscribeToConfirmations(() => {
    setText('');
    setRequest(currentConfirmation());
  }), []);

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
      onConfirm={() => settleConfirmation(answer)}
      onClose={() => settleConfirmation(null)}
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
