import { Globe } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import type { ConnectionGuide } from './connectionGuides';
import type { OnboardingConnectionId } from './onboardingTypes';

export function StepNumber({ value, small = false }: { value: number; small?: boolean }) {
  return (
    <span
      className={`flex shrink-0 items-center justify-center rounded-full bg-purple-600 font-bold text-white ${
        small ? 'h-5 w-5 text-[11px]' : 'h-6 w-6 text-xs'
      }`}
    >
      {value}
    </span>
  );
}

/**
 * The printer's own screen, drawn: the lines the person has to find carry the
 * same numbers as the steps beside it. A drawing, not a photo: menus differ
 * between firmware versions, and the caption says so where they do.
 */
export function PrinterScreenSketch({
  connection,
  screen,
  steps,
}: {
  connection: OnboardingConnectionId;
  screen: NonNullable<ConnectionGuide['screen']>;
  /** The numbers of the steps shown beside it. */
  steps: ReadonlySet<number>;
}) {
  const { t } = useTranslation();
  const text = `printerWizard.guide.${connection}.screen`;
  const valueOf = (value: ConnectionScreenValue) => (typeof value === 'string'
    ? value
    : t(value.on ? 'printerWizard.guide.common.on' : 'printerWizard.guide.common.off'));
  const rows = screen.rows.map((row) => (row.step != null && steps.has(row.step)
    ? row : { ...row, step: undefined }));

  return (
    <figure className="w-full max-w-[270px] shrink-0 self-start" aria-label={t(`${text}.caption`)}>
      {screen.look === 'browser' ? (
        <div className="overflow-hidden rounded-2xl border-[5px] border-[#2b2f3b] bg-[#0c0e14]">
          <div className="flex items-center gap-1.5 border-b border-white/10 bg-white/[0.06] px-2.5 py-2">
            {rows.map((row) => (
              <div
                key={row.id}
                className="flex min-w-0 flex-1 items-center gap-2 rounded-lg border border-purple-400/75 bg-purple-500/20 px-2 py-1.5"
              >
                <Globe className="h-3.5 w-3.5 shrink-0 text-purple-200/80" />
                <span className="min-w-0 flex-1 truncate font-mono text-xs font-semibold text-white">
                  {valueOf(row.value)}
                </span>
                {row.step != null && <StepNumber value={row.step} small />}
              </div>
            ))}
          </div>
          <div className="grid grid-cols-[1fr_2fr] gap-2 p-3" aria-hidden="true">
            <span className="h-14 rounded-lg bg-white/[0.06]" />
            <span className="h-14 rounded-lg bg-white/[0.06]" />
          </div>
        </div>
      ) : (
        <div className="rounded-2xl border-[5px] border-[#2b2f3b] bg-[#0c0e14] p-3">
          <p className="mb-2 text-[11px] text-slate-400">{t(`${text}.path`)}</p>
          <div className="grid gap-1.5">
            {rows.map((row) => (
              <div
                key={row.id}
                className={`flex items-center gap-2 rounded-lg border px-2.5 py-1.5 ${
                  row.step != null
                    ? 'border-purple-400/75 bg-purple-500/20'
                    : 'border-transparent bg-white/5'
                }`}
              >
                <span className="min-w-0 flex-1 text-[11px] text-purple-100/80">
                  {t(`${text}.rows.${row.id}`)}
                </span>
                <span className="font-mono text-xs font-semibold text-white">{valueOf(row.value)}</span>
                {row.step != null && <StepNumber value={row.step} small />}
              </div>
            ))}
          </div>
        </div>
      )}
      <figcaption className="mt-2 text-center text-xs text-purple-200/75">
        {t(`${text}.caption`)}
      </figcaption>
    </figure>
  );
}

type ConnectionScreenValue = NonNullable<ConnectionGuide['screen']>['rows'][number]['value'];
