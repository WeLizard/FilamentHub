import type { PhysicalPrinter } from '../api/client';
import type { PrintJobUsageIssue } from '../types/api';
import { printerSlotName } from './materialSlotComparison';

type Translate = (key: string, options?: Record<string, unknown>) => string;

/** Grams as a person reads them: whole ones, with a decimal while there are few. */
export function usageGrams(weight: number, locale: string): string {
  return new Intl.NumberFormat(locale, { maximumFractionDigits: weight < 10 ? 1 : 0 }).format(weight);
}

/** Why a print was not fully deducted, in the person's words and slot numbers. */
export function usageIssueText(
  issue: PrintJobUsageIssue,
  printer: Pick<PhysicalPrinter, 'material_systems'>,
  t: Translate,
  locale: string,
): string {
  const slot = issue.slot_index == null ? null : printerSlotName(printer, issue.slot_index, t);
  const key = `printJobs.usageIssues.reason.${issue.reason}`;
  const reason = t(slot == null && issue.reason === 'spool_empty' ? `${key}_no_slot` : key, {
    slot: slot ?? t('profilePage.spoolGateStep.gateLabel'),
    defaultValue: t('printJobs.usageIssues.reason.unknown'),
  });
  if (issue.used_weight_g != null) {
    return `${reason} ${t('printJobs.usageIssues.uncharged', { value: usageGrams(issue.used_weight_g, locale) })}`;
  }
  if (issue.estimated_weight_g != null) {
    return `${reason} ${t('printJobs.usageIssues.unchargedAbout', { value: usageGrams(issue.estimated_weight_g, locale) })}`;
  }
  return reason;
}
