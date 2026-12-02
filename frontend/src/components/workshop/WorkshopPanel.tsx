import { useState, type FormEvent, type ReactNode } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Layers, Loader2, LogOut, Mail, UserMinus, Users, X } from 'lucide-react';

import {
  workshopAPI,
  type UserSpool,
  type WorkshopOverview,
  type WorkshopPrinter,
  type WorkshopRole,
  type WorkshopSlot,
} from '../../api/client';
import { apiErrorDetail } from '../../utils/apiErrorDetail';
import { translateApiError } from '../../utils/translateApiError';
import { ConfirmModal } from '../ConfirmModal';
import { Dropdown } from '../Dropdown';
import { Printer3DIcon } from '../icons/Printer3DIcon';
import { ModalOverlay } from '../ModalOverlay';

const OVERVIEW_KEY = ['workshop', 'overview'] as const;
const PRINTERS_KEY = ['workshop', 'printers'] as const;
const SHELF_KEY = ['workshop', 'shelf'] as const;

const SECTION =
  'rounded-[1.75rem] border border-white/10 bg-slate-950/55 p-5 shadow-2xl shadow-black/20 md:p-6';
const BUTTON =
  'inline-flex items-center gap-2 rounded-xl border border-cyan-400/30 bg-cyan-400/10 px-4 py-2.5 text-sm font-medium text-cyan-50 transition hover:bg-cyan-400/20 disabled:cursor-not-allowed disabled:opacity-50';
const QUIET_BUTTON =
  'inline-flex items-center gap-2 rounded-xl border border-white/15 px-3 py-2 text-sm text-gray-200 transition hover:bg-white/10 disabled:cursor-not-allowed disabled:opacity-50';

function spoolColor(spool: UserSpool): string | null {
  return spool.filament?.color_hex ?? spool.extra?.color_hex ?? null;
}

function spoolName(spool: UserSpool, fallback: string): string {
  const filament = spool.filament;
  const parts = filament
    ? [filament.brand_name, filament.material_type, filament.color_name ?? filament.name]
    : [spool.extra?.vendor, spool.extra?.material, spool.extra?.display_name];
  return parts.filter(Boolean).join(' · ') || fallback;
}

/** Names of the other members by account, to say whose a spool is. */
type OwnerNames = Record<number, string>;

function SpoolLine({ spool, owners }: { spool: UserSpool; owners?: OwnerNames }) {
  const { t } = useTranslation();
  const color = spoolColor(spool);
  const owner = owners?.[spool.user_id];
  return (
    <span className="flex min-w-0 items-center gap-2">
      <span
        aria-hidden="true"
        className="h-4 w-4 shrink-0 rounded-full border border-white/25"
        style={{ backgroundColor: color ? `#${color.replace(/^#/, '')}` : 'transparent' }}
      />
      <span className="min-w-0 truncate text-sm text-gray-100">
        {spoolName(spool, t('workshop.spoolUnnamed', { id: spool.id }))}
      </span>
      <span className="shrink-0 text-xs text-gray-400">
        {t('workshop.grams', { count: Math.round(spool.remaining_weight_g) })}
      </span>
      {owner && (
        <span className="max-w-[9rem] shrink-0 truncate rounded-full border border-white/15 px-2 py-0.5 text-xs text-gray-300">
          {owner}
        </span>
      )}
    </span>
  );
}

function ShareSwitch({
  checked,
  disabled,
  label,
  onChange,
}: {
  checked: boolean;
  disabled?: boolean;
  label: string;
  onChange: (next: boolean) => void;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={`relative h-6 w-11 shrink-0 rounded-full border transition focus:outline-none focus:ring-2 focus:ring-purple-500 disabled:cursor-not-allowed disabled:opacity-50 ${
        checked ? 'border-cyan-300/60 bg-cyan-400/40' : 'border-white/20 bg-white/10'
      }`}
    >
      <span
        aria-hidden="true"
        className={`absolute top-0.5 h-4.5 w-4.5 rounded-full bg-white transition-all ${
          checked ? 'left-[1.375rem]' : 'left-0.5'
        }`}
        style={{ height: '1.125rem', width: '1.125rem' }}
      />
    </button>
  );
}

function SectionHeading({ icon, title, count }: { icon: ReactNode; title: string; count?: string }) {
  return (
    <div className="mb-3 flex items-center gap-3">
      <div className="shrink-0 rounded-xl bg-cyan-400/10 p-2 text-cyan-300">{icon}</div>
      <h4 className="text-base font-bold text-white">{title}</h4>
      {count && <span className="text-xs text-gray-400">{count}</span>}
    </div>
  );
}

interface SlotPickerProps {
  printer: WorkshopPrinter;
  owners: OwnerNames;
  slot: WorkshopSlot;
  onClose: () => void;
  onAssign: (spool: UserSpool | null) => void;
  busy: boolean;
  error: string | null;
}

function SlotPicker({ printer, owners, slot, onClose, onAssign, busy, error }: SlotPickerProps) {
  const { t } = useTranslation();
  const choices = useQuery({
    queryKey: ['workshop', 'printer-spools', printer.id],
    queryFn: ({ signal }) => workshopAPI.printerSpools(printer.id, signal),
  });
  return (
    <ModalOverlay onClose={onClose}>
      <div className="flex max-h-[85vh] w-full max-w-lg flex-col rounded-2xl border border-white/20 bg-gray-900 p-5">
        <div className="mb-3 flex items-start gap-3">
          <div className="min-w-0 flex-1">
            <h3 className="text-lg font-bold text-white">{t('workshop.picker.title')}</h3>
            <p className="mt-0.5 truncate text-xs text-gray-400">
              {printer.name}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label={t('common.close')}
            className="rounded-lg p-2 text-gray-400 hover:bg-white/10 hover:text-white"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
        <div className="min-h-0 flex-1 space-y-1 overflow-y-auto pr-1">
          {choices.isLoading && (
            <p className="flex items-center gap-2 py-4 text-sm text-gray-400">
              <Loader2 className="h-4 w-4 animate-spin" />
              {t('workshop.loading')}
            </p>
          )}
          {choices.data?.length === 0 && (
            <p className="py-4 text-sm text-gray-400">{t('workshop.picker.empty')}</p>
          )}
          {choices.data?.map((spool) => (
            <button
              key={spool.id}
              type="button"
              disabled={busy || spool.id === slot.spool_id}
              onClick={() => onAssign(spool)}
              className="flex w-full items-center rounded-xl border border-white/10 px-3 py-2.5 text-left transition hover:bg-white/10 disabled:cursor-not-allowed disabled:opacity-50"
            >
              <SpoolLine spool={spool} owners={owners} />
            </button>
          ))}
        </div>
        {error && (
          <p role="alert" className="mt-3 text-sm text-red-300">
            {error}
          </p>
        )}
        <p className="mt-3 text-xs text-gray-500">{t('workshop.picker.note')}</p>
        {slot.spool_id !== null && (
          <button
            type="button"
            disabled={busy}
            onClick={() => onAssign(null)}
            className={`${QUIET_BUTTON} mt-3 self-start`}
          >
            {t('workshop.picker.clear')}
          </button>
        )}
      </div>
    </ModalOverlay>
  );
}

function SharedPrinterCard({ printer, owners }: { printer: WorkshopPrinter; owners: OwnerNames }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [picking, setPicking] = useState<WorkshopSlot | null>(null);
  const [error, setError] = useState<string | null>(null);
  const assign = useMutation({
    mutationFn: ({ slot, spool }: { slot: WorkshopSlot; spool: UserSpool | null }) =>
      workshopAPI.assignSlot(printer.id, slot, spool),
    onSuccess: async () => {
      setPicking(null);
      setError(null);
      await queryClient.invalidateQueries({ queryKey: PRINTERS_KEY });
      await queryClient.invalidateQueries({ queryKey: ['workshop', 'printer-spools', printer.id] });
    },
    onError: async (requestError: unknown) => {
      setError(translateApiError(t, apiErrorDetail(requestError), t('workshop.error')));
      // Someone else may have changed the slot meanwhile: show what is there now.
      await queryClient.invalidateQueries({ queryKey: PRINTERS_KEY });
    },
  });
  const slots = printer.material_systems.flatMap((system) =>
    system.slots.map((slot) => ({ system, slot })),
  );
  return (
    <div className="min-w-0 rounded-2xl border border-white/10 bg-white/[0.03] p-4">
      <div className="flex items-center gap-3">
        <Printer3DIcon className="shrink-0 text-cyan-200" size={28} />
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-semibold text-white">{printer.name}</p>
          <p className="truncate text-xs text-gray-400">
            {printer.is_mine
              ? t('workshop.printers.mine')
              : t('workshop.printers.owner', { owner: printer.owner_name })}
          </p>
        </div>
      </div>
      {slots.length === 0 ? (
        <p className="mt-3 text-xs text-gray-500">{t('workshop.printers.noSlots')}</p>
      ) : (
        <ul className="mt-3 space-y-2">
          {slots.map(({ system, slot }) => (
            <li
              key={slot.id}
              className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-xl border border-white/10 px-3 py-2"
            >
              <span className="shrink-0 text-xs text-gray-400">
                {slot.label ||
                  (slots.length > 1
                    ? t('workshop.printers.slot', { number: slot.provider_index + 1 })
                    : system.name)}
              </span>
              <span className="min-w-0 flex-1">
                {slot.spool ? (
                  <SpoolLine spool={slot.spool} owners={owners} />
                ) : (
                  <span className="text-sm text-gray-500">{t('workshop.printers.empty')}</span>
                )}
              </span>
              <button
                type="button"
                onClick={() => {
                  setError(null);
                  setPicking(slot);
                }}
                className={QUIET_BUTTON}
              >
                {slot.spool ? t('workshop.printers.change') : t('workshop.printers.put')}
              </button>
            </li>
          ))}
        </ul>
      )}
      {picking && (
        <SlotPicker
          printer={printer}
          owners={owners}
          slot={picking}
          busy={assign.isPending}
          error={error}
          onClose={() => setPicking(null)}
          onAssign={(spool) => assign.mutate({ slot: picking, spool })}
        />
      )}
    </div>
  );
}

/** The family workshop in its trial: people, shared printers and the shared shelf. */
export function WorkshopPanel() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [email, setEmail] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<{ memberId: number; leaving: boolean } | null>(
    null,
  );

  const overview = useQuery({
    queryKey: OVERVIEW_KEY,
    queryFn: ({ signal }) => workshopAPI.overview(signal),
  });
  const workshop = overview.data?.workshop ?? null;
  const printers = useQuery({
    queryKey: PRINTERS_KEY,
    queryFn: ({ signal }) => workshopAPI.printers(signal),
    enabled: workshop !== null,
  });
  const shelf = useQuery({
    queryKey: SHELF_KEY,
    queryFn: ({ signal }) => workshopAPI.shelf(signal),
    enabled: workshop !== null,
  });

  const change = useMutation({
    mutationFn: (action: () => Promise<WorkshopOverview | void>) => action(),
    onSuccess: async (data) => {
      setError(null);
      if (data) queryClient.setQueryData(OVERVIEW_KEY, data);
      else await queryClient.invalidateQueries({ queryKey: OVERVIEW_KEY });
      await queryClient.invalidateQueries({ queryKey: PRINTERS_KEY });
      await queryClient.invalidateQueries({ queryKey: SHELF_KEY });
    },
    onError: (requestError: unknown) => {
      setError(translateApiError(t, apiErrorDetail(requestError), t('workshop.error')));
    },
  });
  const busy = change.isPending;

  if (!overview.data) return null;
  const { can_create: canCreate, pending_invites: pendingInvites, my_printers: myPrinters } =
    overview.data;
  if (!workshop && !canCreate && pendingInvites.length === 0) return null;

  const errorLine = error && (
    <p role="alert" className="mt-3 text-sm text-red-300">
      {error}
    </p>
  );
  const heading = (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
      <h3 className="text-lg font-bold text-white">{t('workshop.title')}</h3>
      <span className="rounded-full border border-amber-300/30 bg-amber-300/10 px-2.5 py-0.5 text-xs text-amber-100">
        {t('workshop.trial')}
      </span>
      <span className="text-xs text-gray-400 sm:ml-auto">{t('workshop.limits')}</span>
    </div>
  );

  if (!workshop) {
    return (
      <section className={SECTION}>
        {heading}
        {pendingInvites.map((invite) => (
          <div
            key={invite.id}
            className="mt-4 flex flex-wrap items-center gap-3 rounded-2xl border border-cyan-400/20 bg-cyan-400/5 p-4"
          >
            <p className="min-w-0 flex-1 text-sm text-gray-200">
              {invite.invited_by_name
                ? t('workshop.invited.by', { name: invite.invited_by_name })
                : t('workshop.invited.anonymous')}
            </p>
            <button
              type="button"
              disabled={busy}
              onClick={() => change.mutate(() => workshopAPI.acceptInvite(invite.id))}
              className={BUTTON}
            >
              {t('workshop.invited.accept')}
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => change.mutate(() => workshopAPI.declineInvite(invite.id))}
              className={QUIET_BUTTON}
            >
              {t('workshop.invited.decline')}
            </button>
          </div>
        ))}
        {canCreate && (
          <div className="mt-4">
            <p className="text-sm leading-6 text-gray-300">{t('workshop.createHint')}</p>
            <button
              type="button"
              disabled={busy}
              onClick={() => change.mutate(() => workshopAPI.create())}
              className={`${BUTTON} mt-3`}
            >
              {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Users className="h-4 w-4" />}
              {t('workshop.create')}
            </button>
          </div>
        )}
        {errorLine}
      </section>
    );
  }

  const isAdmin = workshop.my_role === 'admin';
  const roleOptions = [
    { value: 'admin', label: t('workshop.roles.admin') },
    { value: 'member', label: t('workshop.roles.member') },
  ];
  const shared = printers.data ?? [];
  // Whose a spool is matters only when it is not the viewer's own.
  const owners: OwnerNames = Object.fromEntries(
    workshop.members.filter((member) => !member.is_me).map((member) => [member.user_id, member.name]),
  );
  const seats = workshop.members.length + workshop.invites.length;
  const submitInvite = (event: FormEvent) => {
    event.preventDefault();
    const address = email.trim();
    if (!address) return;
    change.mutate(async () => {
      const data = await workshopAPI.invite(address, 'member');
      setEmail('');
      return data;
    });
  };

  return (
    <div className="space-y-4">
      {heading}
      <div className="grid items-start gap-4 lg:grid-cols-2">
      <section className={SECTION}>
        <div>
          <SectionHeading
            icon={<Users className="h-5 w-5" />}
            title={t('workshop.members.title')}
            count={t('workshop.outOf', {
              count: workshop.members.length,
              limit: workshop.limits.members,
            })}
          />
          <ul className="divide-y divide-white/10">
            {workshop.members.map((member) => (
              <li key={member.id} className="flex flex-wrap items-center gap-3 py-2.5">
                <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-cyan-400/15 text-sm font-semibold text-cyan-100">
                  {member.name.slice(0, 1).toUpperCase()}
                </span>
                <span className="min-w-0 flex-1 truncate text-sm text-gray-100">
                  {member.name}
                  {member.is_me && (
                    <span className="ml-2 text-xs text-gray-400">{t('workshop.members.you')}</span>
                  )}
                </span>
                {isAdmin && !member.is_me ? (
                  <Dropdown
                    size="sm"
                    className="w-44"
                    clearable={false}
                    value={member.role}
                    options={roleOptions}
                    disabled={busy}
                    onChange={(value) =>
                      change.mutate(() =>
                        workshopAPI.setMemberRole(member.id, value as WorkshopRole),
                      )
                    }
                  />
                ) : (
                  <span className="text-xs text-gray-400">
                    {t(`workshop.roles.${member.role}`)}
                  </span>
                )}
                {(isAdmin || member.is_me) && (
                  <button
                    type="button"
                    disabled={busy}
                    aria-label={
                      member.is_me
                        ? t('workshop.members.leave')
                        : t('workshop.members.remove', { name: member.name })
                    }
                    title={
                      member.is_me
                        ? t('workshop.members.leave')
                        : t('workshop.members.remove', { name: member.name })
                    }
                    onClick={() => setConfirming({ memberId: member.id, leaving: member.is_me })}
                    className="rounded-lg border border-white/15 p-2 text-gray-300 transition hover:bg-white/10 hover:text-white disabled:opacity-50"
                  >
                    {member.is_me ? (
                      <LogOut className="h-4 w-4" />
                    ) : (
                      <UserMinus className="h-4 w-4" />
                    )}
                  </button>
                )}
              </li>
            ))}
            {workshop.invites.map((invite) => (
              <li key={`invite-${invite.id}`} className="flex flex-wrap items-center gap-3 py-2.5">
                <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-white/10 text-gray-300">
                  <Mail className="h-4 w-4" />
                </span>
                <span className="min-w-0 flex-1 truncate text-sm text-gray-300">{invite.email}</span>
                <span className="text-xs text-gray-400">
                  {t('workshop.invite.waitingUntil', {
                    date: new Date(invite.expires_at).toLocaleDateString(),
                  })}
                </span>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => change.mutate(() => workshopAPI.revokeInvite(invite.id))}
                  className={QUIET_BUTTON}
                >
                  {t('workshop.invite.revoke')}
                </button>
              </li>
            ))}
          </ul>
          {isAdmin && seats < workshop.limits.members && (
            <form onSubmit={submitInvite} className="mt-3 flex flex-wrap gap-2">
              <input
                type="email"
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                placeholder="name@example.com"
                aria-label={t('workshop.invite.email')}
                className="min-w-0 flex-1 basis-56 rounded-xl border border-white/15 bg-white/5 px-3 py-2.5 text-sm text-white placeholder:text-gray-500 focus:outline-none focus:ring-2 focus:ring-purple-500"
              />
              <button type="submit" disabled={busy || !email.trim()} className={BUTTON}>
                <Mail className="h-4 w-4" />
                {t('workshop.invite.send')}
              </button>
            </form>
          )}
          {isAdmin && <p className="mt-2 text-xs text-gray-500">{t('workshop.invite.hint')}</p>}
        </div>
        {errorLine}
      </section>

      <section className={SECTION}>
        <SectionHeading
          icon={<Printer3DIcon size={20} />}
          title={t('workshop.printers.title')}
          count={t('workshop.outOf', {
            count: workshop.shared_printer_count,
            limit: workshop.limits.shared_printers,
          })}
        />
        {myPrinters.length === 0 ? (
          <p className="text-sm text-gray-400">{t('workshop.printers.noneOwn')}</p>
        ) : (
          <>
          <p className="mb-3 text-xs leading-5 text-gray-400">{t('workshop.printers.hint')}</p>
          <ul className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {myPrinters.map((printer) => (
              <li
                key={printer.id}
                className={`flex min-w-0 items-center gap-2.5 rounded-xl border px-3 py-2 ${
                  printer.shared ? 'border-cyan-400/30 bg-cyan-400/[0.06]' : 'border-white/10'
                }`}
              >
                <Printer3DIcon className="shrink-0 text-gray-300" size={18} />
                <span className="min-w-0 flex-1 truncate text-sm text-gray-100" title={printer.name}>
                  {printer.name}
                </span>
                <ShareSwitch
                  checked={printer.shared}
                  disabled={
                    busy ||
                    (!printer.shared &&
                      workshop.shared_printer_count >= workshop.limits.shared_printers)
                  }
                  label={t('workshop.printers.share', { name: printer.name })}
                  onChange={(next) =>
                    change.mutate(() => workshopAPI.sharePrinter(printer.id, next))
                  }
                />
              </li>
            ))}
          </ul>
          </>
        )}
      </section>
      </div>

      {shared.length > 0 && (
        <section className={SECTION}>
          <SectionHeading
            icon={<Printer3DIcon size={20} />}
            title={t('workshop.printers.inUse')}
          />
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
            {shared.map((printer) => (
              <SharedPrinterCard key={printer.id} printer={printer} owners={owners} />
            ))}
          </div>
        </section>
      )}

      <section className={SECTION}>
        <div className="flex items-start gap-3">
          <div className="shrink-0 rounded-xl bg-cyan-400/10 p-2 text-cyan-300">
            <Layers className="h-5 w-5" />
          </div>
          <div className="min-w-0 flex-1">
            <h4 className="text-base font-bold text-white">{t('workshop.shelf.title')}</h4>
            <p className="mt-0.5 text-sm text-gray-400">{t('workshop.shelf.note')}</p>
          </div>
          <ShareSwitch
            checked={workshop.my_share_spools}
            disabled={busy}
            label={t('workshop.shelf.share')}
            onChange={(next) => change.mutate(() => workshopAPI.setShareSpools(next))}
          />
        </div>
        {(shelf.data?.owners ?? []).map((owner) => (
          <div key={owner.user_id} className="mt-4">
            <p className="text-xs text-gray-400">
              {t('workshop.shelf.of', { name: owner.name, count: owner.spools.length })}
            </p>
            {owner.spools.length === 0 ? (
              <p className="mt-1 text-sm text-gray-500">{t('workshop.shelf.empty')}</p>
            ) : (
              <ul className="mt-2 grid grid-cols-1 gap-1.5 sm:grid-cols-2 xl:grid-cols-3">
                {owner.spools.map((spool) => (
                  <li key={spool.id} className="min-w-0 rounded-xl border border-white/10 px-3 py-2">
                    <SpoolLine spool={spool} />
                  </li>
                ))}
              </ul>
            )}
            {owner.truncated && (
              <p className="mt-1 text-xs text-gray-500">{t('workshop.shelf.truncated')}</p>
            )}
          </div>
        ))}
      </section>

      <ConfirmModal
        isOpen={confirming !== null}
        onClose={() => setConfirming(null)}
        variant="warning"
        isLoading={busy}
        title={confirming?.leaving ? t('workshop.confirm.leaveTitle') : t('workshop.confirm.removeTitle')}
        message={
          confirming?.leaving ? t('workshop.confirm.leaveMessage') : t('workshop.confirm.removeMessage')
        }
        confirmText={
          confirming?.leaving ? t('workshop.members.leave') : t('workshop.confirm.remove')
        }
        onConfirm={() => {
          if (!confirming) return;
          const { memberId, leaving } = confirming;
          setConfirming(null);
          change.mutate(() =>
            leaving ? workshopAPI.leave() : workshopAPI.removeMember(memberId),
          );
        }}
      />
    </div>
  );
}
