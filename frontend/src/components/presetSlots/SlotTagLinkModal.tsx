import { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { type UserSpool } from '../../api/client';
import { translateApiError } from '../../utils/translateApiError';
import { Dropdown } from '../Dropdown';
import { ModalOverlay } from '../ModalOverlay';
import { toast } from '../Toast';
import { linkSlotTag, SlotTagChanged, type SlotTagTarget } from './slotTagBinding';

export function SlotTagLinkModal({ target, slotLabel, spools, onClose, onCreate }: {
  target: SlotTagTarget;
  slotLabel: string;
  spools: UserSpool[];
  onClose: () => void;
  onCreate?: () => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [selected, setSelected] = useState<number | ''>('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const options = spools
    .filter((spool) => spool.state === 'shelf' || spool.state === 'active')
    .map((spool) => ({
      value: spool.id,
      label: [
        spool.filament?.name || spool.extra?.display_name || t('profilePage.spoolNoFilament'),
        spool.lot_nr,
        `#${spool.id}`,
        `${Math.round(spool.remaining_weight_g)} ${t('common.unitGram')}`,
      ].filter(Boolean).join(' · '),
    }));

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (saving || typeof selected !== 'number') return;
    setSaving(true);
    setError(null);
    try {
      await linkSlotTag(target, selected);
      toast.success(t('spoolTags.linked'));
      void queryClient.invalidateQueries({ queryKey: ['spool-tags'] });
      onClose();
    } catch (failure) {
      const detail = (failure as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
      setError(failure instanceof SlotTagChanged
        ? t('spoolTags.slotChanged')
        : translateApiError(t, detail, t('spoolTags.error')));
    } finally {
      void queryClient.invalidateQueries({ queryKey: ['physical-printers'] });
      setSaving(false);
    }
  };

  return (
    <ModalOverlay onClose={() => { if (!saving) onClose(); }}>
      <form onSubmit={submit} className="w-full max-w-md space-y-4 rounded-2xl border border-white/20 bg-gray-900 p-5">
        <div>
          <h3 className="font-semibold text-white">{t('spoolTags.linkSlot')}</h3>
          <p className="mt-1 break-all text-xs text-gray-400">{slotLabel} · {target.uid}</p>
        </div>
        <Dropdown
          label={t('spoolTags.chooseSpool')}
          value={selected}
          options={options}
          disabled={saving}
          onChange={(value) => setSelected(typeof value === 'number' ? value : '')}
          filterable
        />
        {error && <p role="alert" className="text-sm text-red-300">{error}</p>}
        <div className="flex flex-wrap items-center gap-2">
          <button type="submit" disabled={saving || selected === ''}
            className="rounded-lg bg-purple-600 px-3 py-2 text-sm text-white hover:bg-purple-500 disabled:opacity-50">
            {t('spoolTags.linkSlot')}
          </button>
          {onCreate && (
            <button type="button" disabled={saving} onClick={onCreate}
              className="rounded-lg border border-white/20 px-3 py-2 text-sm text-white hover:bg-white/10 disabled:opacity-50">
              {t('profilePage.spoolsAdd')}
            </button>
          )}
          <button type="button" disabled={saving} onClick={onClose} data-modal-initial-focus
            className="rounded-lg px-3 py-2 text-sm text-gray-300 hover:bg-white/10 disabled:opacity-50">
            {t('common.cancel')}
          </button>
        </div>
      </form>
    </ModalOverlay>
  );
}
