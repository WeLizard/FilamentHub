import { useTranslation } from 'react-i18next';
import { Check } from 'lucide-react';

export type WizardVisualStep = 'choose' | 'connection' | 'feed' | 'review' | 'batch-review' | 'done';

interface WizardStepperProps {
  currentStep: WizardVisualStep;
  onSelectStep?: (step: 'choose' | 'connection' | 'feed' | 'review') => void;
  /** Some printer is still not connected: that step is passed, but not done. */
  connectionPending?: boolean;
}

const STEPS: Array<{ id: 'choose' | 'connection' | 'feed' | 'review'; number: number; labelKey: string }> = [
  { id: 'choose', number: 1, labelKey: 'printerSetup.stepper.printers' },
  { id: 'connection', number: 2, labelKey: 'printerSetup.stepper.connection' },
  { id: 'feed', number: 3, labelKey: 'printerSetup.stepper.feed' },
  { id: 'review', number: 4, labelKey: 'printerSetup.stepper.review' },
];

function stepOrder(step: WizardVisualStep): number {
  switch (step) {
    case 'choose': return 1;
    case 'connection': return 2;
    case 'feed': return 3;
    case 'review':
    case 'batch-review': return 4;
    case 'done': return 5;
  }
}

export function WizardStepper({
  currentStep, onSelectStep, connectionPending = false,
}: WizardStepperProps) {
  const { t } = useTranslation();
  const activeOrder = stepOrder(currentStep);

  return (
    <nav aria-label={t('printerSetup.stepper.ariaLabel')} className="border-b border-white/10 bg-white/[0.02] px-6 py-4 sm:px-8">
      <ol className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 text-xs sm:flex-nowrap">
        {STEPS.map((item, idx) => {
          const isPassed = activeOrder > item.number;
          const isCompleted = isPassed && !(connectionPending && item.id === 'connection');
          const isCurrent = activeOrder === item.number;
          const clickable = Boolean(onSelectStep && isPassed && currentStep !== 'done' && currentStep !== 'batch-review');
          const content = (
            <>
              <span
                aria-current={isCurrent ? 'step' : undefined}
                className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-full border text-xs font-semibold transition-colors ${
                  isCompleted
                    ? 'border-emerald-400/50 bg-emerald-500/15 text-emerald-300'
                    : isCurrent
                      ? 'border-purple-300/70 bg-purple-600 text-white shadow-sm shadow-purple-500/30'
                      : 'border-purple-200/20 bg-white/5 text-purple-200/60'
                }`}
              >
                {isCompleted ? <Check className="h-3.5 w-3.5" /> : item.number}
              </span>
              <span className={`whitespace-nowrap ${isCurrent ? 'font-semibold text-white' : isCompleted ? 'text-purple-100/90' : 'text-purple-200/60'}`}>
                {t(item.labelKey)}
              </span>
            </>
          );

          return (
            <li key={item.id} className={`flex items-center gap-2 ${idx < STEPS.length - 1 ? 'sm:flex-1' : 'shrink-0'}`}>
              {clickable ? (
                <button
                  type="button"
                  onClick={() => onSelectStep?.(item.id)}
                  className="flex shrink-0 items-center gap-2 rounded-lg px-1 py-0.5 hover:bg-white/5"
                >
                  {content}
                </button>
              ) : (
                <span className="flex shrink-0 items-center gap-2">{content}</span>
              )}
              {idx < STEPS.length - 1 && (
                <span aria-hidden="true" className={`hidden h-px flex-1 sm:block ${isCompleted ? 'bg-emerald-400/30' : 'bg-purple-200/15'}`} />
              )}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
