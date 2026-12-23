/**
 * OAuth entry point for the OrcaSlicer plugin, opened in the user's real browser.
 *
 * The plugin can't run provider consent inside its embedded WebView, so
 * the embedded SPA first creates a server-backed one-time handoff, then asks
 * the host to open its browser URL here. The high-entropy flow ID stays in this tab's sessionStorage while
 * the provider flow runs; account tokens are delivered only to the plugin's
 * separate polling secret and never appear in a browser URL.
 *
 * The page asks before it goes to the provider. Whoever created the flow holds
 * its polling secret, so a link sent by someone else would otherwise sign the
 * visitor's account into that person's OrcaSlicer without a single click.
 */

import { useEffect, useRef, useState } from 'react';
import { useParams, useSearchParams } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { Loader2, AlertCircle, ShieldAlert } from 'lucide-react';
import { SEOHead } from '../components/SEOHead';
import { authAPI } from '../api/client';
import { translateApiError } from '../utils/translateApiError';
import {
  clearPluginOAuthHandoff,
  rememberPluginOAuthHandoff,
} from '../utils/pluginBridge';
import { apiErrorDetail } from '../utils/apiErrorDetail';

const VALID_PROVIDERS = new Set(['google', 'yandex']);
type PluginOAuthProvider = 'google' | 'yandex';

export function OAuthPluginStartPage() {
  const { t } = useTranslation();
  const { provider } = useParams<{ provider: string }>();
  const [searchParams] = useSearchParams();
  const [error, setError] = useState<string | null>(null);
  const [flowId, setFlowId] = useState<string | null>(null);
  const [redirecting, setRedirecting] = useState(false);
  const startedRef = useRef(false);

  useEffect(() => {
    if (startedRef.current) return;
    startedRef.current = true;

    const flow = searchParams.get('flow') || '';
    window.history.replaceState(window.history.state, '', window.location.pathname);

    if (
      !provider
      || !VALID_PROVIDERS.has(provider)
      || !rememberPluginOAuthHandoff(flow)
    ) {
      setError(t('pluginOAuth.startError'));
      return;
    }
    setFlowId(flow);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const continueToProvider = async () => {
    if (!flowId || redirecting) return;
    setRedirecting(true);
    try {
      const { url } = await authAPI.authorizePluginOAuthFlow(flowId, provider as PluginOAuthProvider);
      window.location.href = url;
    } catch (err) {
      clearPluginOAuthHandoff();
      const detail = apiErrorDetail(err);
      setError(translateApiError(t, detail, t('pluginOAuth.startError')));
    }
  };

  const providerName = t(`pluginOAuth.provider.${provider === 'yandex' ? 'yandex' : 'google'}`);

  return (
    <div className="min-h-screen bg-gray-950 flex items-center justify-center">
      <SEOHead allowAI={false} />
      {error ? (
        <div className="flex flex-col items-center gap-4 text-center max-w-sm px-4">
          <div className="w-16 h-16 rounded-full bg-red-500/10 flex items-center justify-center">
            <AlertCircle className="w-8 h-8 text-red-400" />
          </div>
          <p className="text-white font-semibold">{t('oauthCallback.error_title')}</p>
          <p className="text-gray-400 text-sm">{error}</p>
        </div>
      ) : flowId && !redirecting ? (
        <div className="flex flex-col gap-4 max-w-md mx-4 rounded-2xl border border-white/10 bg-white/5 p-6">
          <h1 className="text-xl font-semibold text-white">{t('pluginOAuth.confirmTitle')}</h1>
          <p className="text-gray-300 text-sm leading-6">{t('pluginOAuth.confirmText', { provider: providerName })}</p>
          <div className="flex gap-3 rounded-xl border border-amber-400/30 bg-amber-400/10 p-3">
            <ShieldAlert className="w-5 h-5 text-amber-300 flex-shrink-0 mt-0.5" />
            <p className="text-amber-100 text-sm leading-6">{t('pluginOAuth.confirmWarning')}</p>
          </div>
          <button
            type="button"
            onClick={() => void continueToProvider()}
            className="self-start px-5 py-2.5 rounded-xl bg-purple-600 hover:bg-purple-700 text-white text-sm font-medium transition-colors"
          >
            {t('pluginOAuth.confirmButton', { provider: providerName })}
          </button>
        </div>
      ) : (
        <div className="flex flex-col items-center gap-4">
          <Loader2 className="w-10 h-10 text-purple-400 animate-spin" />
          <p className="text-gray-400 text-sm">{t('pluginOAuth.startRedirecting')}</p>
        </div>
      )}
    </div>
  );
}
