import { useState, type FormEvent, type ReactNode } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Loader2, LogOut, Mail, UserMinus, Users } from 'lucide-react';

import { workshopAPI, type WorkshopOverview, type WorkshopRole } from '../../api/client';
import { apiErrorDetail } from '../../utils/apiErrorDetail';
import { translateApiError } from '../../utils/translateApiError';
import { ConfirmModal } from '../ConfirmModal';
import { Dropdown } from '../Dropdown';
import { refreshAfterMembershipChange, WORKSHOP_OVERVIEW_KEY } from './workshopQueries';

const SECTION =
  'rounded-[1.75rem] border border-white/10 bg-slate-950/55 p-5 shadow-2xl shadow-black/20 md:p-6';
const BUTTON =
  'inline-flex items-center gap-2 rounded-xl border border-cyan-400/30 bg-cyan-400/10 px-4 py-2.5 text-sm font-medium text-cyan-50 transition hover:bg-cyan-400/20 disabled:cursor-not-allowed disabled:opacity-50';
const QUIET_BUTTON =
  'inline-flex items-center gap-2 rounded-xl border border-white/15 px-3 py-2 text-sm text-gray-200 transition hover:bg-white/10 disabled:cursor-not-allowed disabled:opacity-50';

function SectionHeading({ icon, title, count }: { icon: ReactNode; title: string; count?: string }) {
  return (
    <div className="mb-3 flex items-center gap-3">
      <div className="shrink-0 rounded-xl bg-cyan-400/10 p-2 text-cyan-300">{icon}</div>
      <h4 className="text-base font-bold text-white">{title}</h4>
      {count && <span className="text-xs text-gray-400">{count}</span>}
    </div>
  );
}

/**
 * The family workshop in its trial: its people. What the members own is common
 * and shows in the ordinary "Printers" and "My filaments" lists.
 */
export function WorkshopPanel() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [email, setEmail] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<{ memberId: number; leaving: boolean } | null>(
    null,
  );

  const overview = useQuery({
    queryKey: WORKSHOP_OVERVIEW_KEY,
    queryFn: ({ signal }) => workshopAPI.overview(signal),
  });
  const workshop = overview.data?.workshop ?? null;

  const change = useMutation({
    mutationFn: (action: () => Promise<WorkshopOverview | void>) => action(),
    onSuccess: async (data) => {
      setError(null);
      if (data) queryClient.setQueryData(WORKSHOP_OVERVIEW_KEY, data);
      await refreshAfterMembershipChange(queryClient);
    },
    onError: (requestError: unknown) => {
      setError(translateApiError(t, apiErrorDetail(requestError), t('workshop.error')));
    },
  });
  const busy = change.isPending;

  if (!overview.data) return null;
  const { can_create: canCreate, pending_invites: pendingInvites } = overview.data;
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
    <div className="max-w-3xl space-y-4">
      {heading}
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
