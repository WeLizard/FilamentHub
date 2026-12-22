import type { PhysicalPrinter } from '../api/client';
import type { PrintJobUsageIssue } from '../types/api';
import { printerSlotName } from './materialSlotComparison';

/** Why a print was not fully deducted, in the person's words and slot numbers. */
export function usageIssueText(
  issue: PrintJobUsageIssue,
  printer: Pick<PhysicalPrinter, 'material_systems'>,
  t: (key: string, options?: Record<string, unknown>) => string,
): string {
  return t(`printJobs.usageIssues.reason.${issue.reason}`, {
    slot: issue.slot_index == null
      ? t('profilePage.spoolGateStep.gateLabel')
      : printerSlotName(printer, issue.slot_index, t),
    defaultValue: t('printJobs.usageIssues.reason.unknown'),
  });
}
