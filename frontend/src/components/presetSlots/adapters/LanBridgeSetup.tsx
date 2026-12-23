import { Activity, Check, Clock, Loader2, LockKeyhole, RefreshCw, Settings2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { formatLastSeen } from '../../../utils/deviceLink';
import type { AdapterViewContext } from './types';
import { useLanBridgeLink } from './useLanBridgeLink';
import type { LanBridgeRoute } from './useLanBridgeLink';

/** The connection of a saved printer in its settings: its state in a line, and what to press. */
export function LanBridgeSetup({ route, ...context }: AdapterViewContext & { route: LanBridgeRoute }) {
  const { t, i18n } = useTranslation();
  const { printer, system } = context;
  const text = `presetSlots.${route.textKey}`;
  const {
    pluginEmbed, canAct, relevant, now, checking, paired, lastObservationAt, freshData,
    busy, outcome, choices, secret, setSecret, connect, refresh,
  } = useLanBridgeLink({ route, ...context });

  if (!relevant) return null;

  const button = 'inline-flex items-center gap-1.5 rounded-lg border border-white/10 bg-white/5 px-2.5 py-1 text-[11px] font-medium text-gray-200 transition hover:bg-white/10 hover:text-white disabled:opacity-40';
  return (
    <div className="mb-3 rounded-lg border border-white/10 bg-white/5 px-3 py-2">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <Activity className="h-3.5 w-3.5 shrink-0 text-gray-400" />
        <span className="text-xs font-medium text-gray-200">{t(`${text}.title`)}</span>
        {/* State wording is shared with the Bambu card: same meaning, same text. */}
        {lastObservationAt ? (
          <span className={`inline-flex items-center gap-1 text-[11px] ${freshData ? 'text-emerald-300' : 'text-gray-400'}`}>
            {freshData ? <Check className="h-3 w-3" /> : <Clock className="h-3 w-3" />}
            {freshData ? t('presetSlots.bambu.connected') : t('deviceLink.lastData', {
              time: formatLastSeen(lastObservationAt, t, i18n.language, now),
            })}
          </span>
        ) : checking ? (
          <span className="inline-flex items-center gap-1 text-[11px] text-gray-400">
            <Loader2 className="h-3 w-3 animate-spin" />{t('presetSlots.bambu.checking')}
          </span>
        ) : (
          <span className="text-[11px] text-gray-400">
            {t(paired ? 'presetSlots.bambu.awaitingFirstData' : 'presetSlots.bambu.notConnected')}
          </span>
        )}
        {canAct ? (
          <span className="ml-auto inline-flex flex-wrap items-center gap-1.5">
            {paired && (
              <button type="button" onClick={() => void refresh()} disabled={busy} className={button}>
                {busy ? <Loader2 className="h-3 w-3 animate-spin" /> : <RefreshCw className="h-3 w-3" />}
                {t(`${text}.refresh`)}
              </button>
            )}
            <button type="button" onClick={() => void connect()} disabled={busy} className={button}>
              {busy && !paired ? <Loader2 className="h-3 w-3 animate-spin" /> : <Settings2 className="h-3 w-3" />}
              {t(paired && printer.is_mine !== false ? `${text}.reconnect` : `${text}.connect`)}
            </button>
          </span>
        ) : !lastObservationAt && (
          <span className="ml-auto inline-flex items-center gap-1.5 rounded-lg bg-white/5 px-2.5 py-1 text-[11px] text-gray-400">
            <LockKeyhole className="h-3 w-3" />
            {t(pluginEmbed ? 'presetSlots.bambu.updatePlugin' : 'presetSlots.bambu.openInPlugin')}
          </span>
        )}
      </div>

      {!paired && (
        <p className="mt-1 text-[11px] leading-4 text-gray-400">{t(`${text}.description`)}</p>
      )}
      {outcome && outcome !== 'choose' && (
        <p role="alert" className="mt-1.5 text-[11px] leading-4 text-amber-200">
          {t(`${text}.result.${outcome}`, {
            defaultValue: t(`${text}.result.invalid`),
          })}
        </p>
      )}
      {canAct && route.secret && outcome && route.secret.outcomes.has(outcome) && (
        <form
          className="mt-2"
          onSubmit={(event) => {
            event.preventDefault();
            const typed = secret.trim();
            if (typed) void connect(undefined, typed);
          }}
        >
          <label htmlFor={`lan-secret-${system.id}`} className="block text-[11px] leading-4 text-gray-300">
            {t(`${text}.secret.label`)}
          </label>
          <div className="mt-1 flex flex-wrap items-center gap-1.5">
            {/* Room for the printer's eight-character code, not the whole row. */}
            <input
              id={`lan-secret-${system.id}`}
              type="text"
              value={secret}
              onChange={(event) => setSecret(event.target.value)}
              maxLength={route.secret.maxLength}
              autoComplete="off"
              spellCheck={false}
              className="w-[14ch] rounded-lg border border-white/10 bg-black/20 px-2 py-1 font-mono text-xs text-gray-100 focus:border-white/30 focus:outline-none"
            />
            <button type="submit" disabled={busy || !secret.trim()} className={button}>
              {busy ? <Loader2 className="h-3 w-3 animate-spin" /> : <Settings2 className="h-3 w-3" />}
              {t(`${text}.secret.submit`)}
            </button>
          </div>
          <p className="mt-1 text-[10px] leading-4 text-gray-500">{t(`${text}.secret.hint`)}</p>
        </form>
      )}
      {choices.length > 0 && (
        <div className="mt-2">
          <p className="text-[11px] leading-4 text-gray-300">{t(`${text}.choose`)}</p>
          <div className="mt-1.5 flex flex-wrap gap-1.5">
            {choices.map((choice) => (
              <button key={choice.connectionRef} type="button" disabled={busy}
                onClick={() => void connect(choice.connectionRef)} className={button}>
                {choice.label}
              </button>
            ))}
          </div>
        </div>
      )}
      <p className="mt-1.5 text-[10px] leading-4 text-gray-500">{t(`${text}.onDemand`)}</p>
      {!paired && (
        <p className="mt-1 flex items-start gap-1.5 text-[10px] leading-4 text-gray-500">
          <LockKeyhole className="mt-0.5 h-3 w-3 shrink-0" />
          {t(`${text}.localOnly`)}
        </p>
      )}
    </div>
  );
}
