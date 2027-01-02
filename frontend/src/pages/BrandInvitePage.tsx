import { useEffect, useState } from 'react';
import { useParams, useNavigate, Link } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { Building2, Loader, XCircle, Upload, Layers, QrCode, RefreshCw } from 'lucide-react';
import { SEOHead } from '../components/SEOHead';
import { brandInvitesAPI } from '../api/client';
import { useAuth } from '../contexts/AuthContext';
import { AuthModal } from '../components/AuthModal';
import { translateApiError } from '../utils/translateApiError';
import type { BrandInvitePublic } from '../types/api';
import { PageBackground } from '../components/PageBackground';

export function BrandInvitePage() {
  const { token = '' } = useParams();
  return <BrandInviteFlow key={token} token={token} />;
}

function BrandInviteFlow({ token }: { token: string }) {
  const navigate = useNavigate();
  const { t } = useTranslation();
  const { user, refreshUser } = useAuth();

  const [lookup, setLookup] = useState<{
    userId: number | undefined;
    invite: BrandInvitePublic | null;
  } | null>(null);
  const userId = user?.id;
  const loading = !lookup || lookup.userId !== userId;
  const invite = lookup?.invite;
  const [attempt, setAttempt] = useState(0);
  const [accepting, setAccepting] = useState(false);
  const [error, setError] = useState('');
  const [authOpen, setAuthOpen] = useState(false);

  useEffect(() => {
    let active = true;
    brandInvitesAPI
      .getByToken(token)
      .then((data) => {
        if (!active) return;
        setLookup({ userId, invite: typeof data?.valid === 'boolean' ? data : null });
      })
      // Registration validates the token again, even if this public preview was interrupted.
      .catch(() => { if (active) setLookup({ userId, invite: null }); });
    return () => {
      active = false;
    };
  }, [token, userId, attempt]);

  const handleAccept = async () => {
    setError('');
    setAccepting(true);
    try {
      await brandInvitesAPI.accept(token);
      await refreshUser();
      navigate('/profile', { state: { brandCabinet: true, editBrand: true } });
    } catch (err) {
      const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
      setError(translateApiError(t, detail, t('brandInvite.errorGeneric')));
    } finally {
      setAccepting(false);
    }
  };

  const isPlatformOnboarding = invite?.purpose === 'platform' || invite?.purpose === 'representative';
  const registrationButton = (
    <div className="text-center">
      <p className="text-gray-300 mb-4">{t(invite?.can_verify_registration
        ? 'brandInvite.registrationVerified' : 'brandInvite.loginPrompt')}</p>
      <button
        type="button"
        onClick={() => setAuthOpen(true)}
        className="inline-block px-6 py-3 bg-gradient-to-r from-purple-600 to-pink-600 hover:from-purple-700 hover:to-pink-700 text-white rounded-xl transition-all"
      >
        {t('brandInvite.loginCta')}
      </button>
    </div>
  );
  const perks = invite?.purpose === 'team' || isPlatformOnboarding ? [] : [
    { icon: Layers, text: t('brandInvite.perkCatalog') },
    { icon: Upload, text: t('brandInvite.perkImport') },
    { icon: QrCode, text: t('brandInvite.perkQr') },
    { icon: RefreshCw, text: t('brandInvite.perkSync') },
  ];

  return (
    <PageBackground className="flex items-center justify-center p-4">
      <SEOHead title={t('brandInvite.title')} allowAI={false} />
      <div className="w-full max-w-lg glass-panel rounded-2xl border border-white/20 shadow-xl p-8">
        <img src="/logo.svg" alt="FilamentHub" className="w-14 h-14 object-contain mx-auto mb-4" />

        {loading ? (
          <div className="text-center">
            <Loader className="w-10 h-10 text-purple-400 animate-spin mx-auto mb-4" />
            <p className="text-gray-300">{t('brandInvite.loading')}</p>
          </div>
        ) : !invite ? (
          <div className="text-center">
            <h2 className="text-2xl font-bold text-white mb-2">{t('brandInvite.title')}</h2>
            {user ? (
              <button type="button" onClick={() => { setLookup(null); setAttempt((n) => n + 1); }}
                className="rounded-xl bg-purple-600 px-6 py-3 text-white hover:bg-purple-700">
                {t('brandInvite.continueApplication')}
              </button>
            ) : registrationButton}
          </div>
        ) : !invite.valid ? (
          <div className="text-center">
            <XCircle className="w-14 h-14 text-red-400 mx-auto mb-4" />
            <h2 className="text-2xl font-bold text-white mb-2">{t('brandInvite.invalidTitle')}</h2>
            <p className="text-gray-300 mb-6">{translateApiError(t, invite.reason, t('brandInvite.invalidMessage'))}</p>
            <Link
              to="/"
              className="inline-block px-6 py-3 bg-white/10 hover:bg-white/20 text-white rounded-xl transition-all"
            >
              {t('brandInvite.toHome')}
            </Link>
          </div>
        ) : (
          <div>
            <h2 className="text-2xl font-bold text-white mb-2 text-center">
              {t(invite.purpose === 'team' ? 'brandInvite.teamTitle' : 'brandInvite.title')}
            </h2>
            <p className="text-gray-300 mb-5 text-center">
              {t(invite.purpose === 'team'
                ? 'brandInvite.teamSubtitle'
                : isPlatformOnboarding
                  ? 'brandInvite.onboardingSubtitle'
                  : 'brandInvite.subtitle', {
                role: t(`brandTeam.roles.${invite.member_role ?? 'editor'}`),
              })}
            </p>

            <div className="mb-6 rounded-xl border border-purple-400/25 bg-purple-400/10 px-4 py-3">
              <div className="flex items-center gap-3">
                <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-purple-400/15 text-purple-200">
                  <Building2 className="h-5 w-5" />
                </span>
                <div className="min-w-0">
                  <p className="text-xs uppercase tracking-[0.16em] text-purple-200/70">
                    {t('brandInvite.invitedBrand')}
                  </p>
                  <p className="truncate text-lg font-semibold text-white">{invite.brand_name}</p>
                </div>
              </div>
              {invite.email && (
                <p className="mt-3 text-xs leading-5 text-gray-400">
                  {t(invite.purpose === 'team' ? 'brandInvite.teamEmailHint' : 'brandInvite.emailHint', { email: invite.email })}
                </p>
              )}
              {invite.purpose === 'territory' && invite.country && (
                <p className="mt-2 text-sm font-medium text-emerald-200">
                  {t('brandInvite.territoryScope', { country: invite.country })}
                </p>
              )}
            </div>

            {isPlatformOnboarding && (
              <p className="mb-6 rounded-xl border border-amber-300/20 bg-amber-300/10 px-4 py-3 text-sm leading-6 text-amber-100">
                {t('brandInvite.onboardingNotice')}
              </p>
            )}

            <ul className="space-y-2 mb-6">
              {perks.map(({ icon: Icon, text }, i) => (
                <li key={i} className="flex items-center gap-3 text-gray-300 text-sm">
                  <span className="shrink-0 w-8 h-8 rounded-lg bg-purple-500/20 border border-purple-500/30 flex items-center justify-center">
                    <Icon className="w-4 h-4 text-purple-300" />
                  </span>
                  {text}
                </li>
              ))}
            </ul>

            {user ? (
              <>
                {error && <p className="text-red-400 text-sm mb-3">{error}</p>}
                <button
                  type="button"
                  onClick={handleAccept}
                  disabled={accepting}
                  className="w-full px-6 py-3 bg-gradient-to-r from-purple-600 to-pink-600 hover:from-purple-700 hover:to-pink-700 text-white rounded-xl transition-all disabled:opacity-50 flex items-center justify-center gap-2"
                >
                  {accepting && <Loader className="w-4 h-4 animate-spin" />}
                  {t(isPlatformOnboarding ? 'brandInvite.continueApplication' : 'brandInvite.accept')}
                </button>
              </>
            ) : registrationButton}
          </div>
        )}
      </div>
      <AuthModal isOpen={authOpen} onClose={() => setAuthOpen(false)} initialMode="register"
        brandInviteToken={invite?.valid === false ? undefined : token} />
    </PageBackground>
  );
}
