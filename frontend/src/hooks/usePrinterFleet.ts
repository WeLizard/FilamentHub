import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { printJobsAPI, stockAlertsAPI, type PhysicalPrinter } from '../api/client';
import {
  fleetRows,
  fleetSummary,
  latestJobByPrinter,
  type FleetRow,
  type FleetSummary,
} from '../utils/printerFleet';
import { stockAlertQueryKeys } from '../utils/spoolQueries';
import { usePrinterSlotSpools } from './usePrinterSlotSpools';

export const RECENT_PRINT_JOBS_KEY = ['print-jobs', 'recent'] as const;
// One request for the whole fleet: a printer whose last print is older than
// these simply shows no last print.
const RECENT_PRINT_JOBS = 50;

/** Everything the fleet view knows about the given printers, most urgent first. */
export function usePrinterFleet(
  printers: readonly PhysicalPrinter[],
  userId: number | null | undefined,
  now: number,
  enabled: boolean,
): { rows: FleetRow[]; summary: FleetSummary } {
  const { i18n } = useTranslation();
  const active = enabled && printers.length > 0;
  const { slotSpools } = usePrinterSlotSpools(printers, { enabled: active });
  const { data: rules } = useQuery({
    queryKey: stockAlertQueryKeys.rules(userId),
    queryFn: ({ signal }) => stockAlertsAPI.rules(signal),
    enabled: active && userId != null,
    staleTime: 60_000,
  });
  const { data: jobs } = useQuery({
    queryKey: [...RECENT_PRINT_JOBS_KEY, userId],
    queryFn: () => printJobsAPI.list({ size: RECENT_PRINT_JOBS }),
    enabled: active,
    staleTime: 60_000,
  });
  return useMemo(() => {
    const rows = active
      ? fleetRows(
          printers,
          {
            spoolsById: new Map(slotSpools.map((spool) => [spool.id, spool])),
            lastJobs: latestJobByPrinter(jobs?.items ?? []),
            rules,
            now,
          },
          i18n.language,
        )
      : [];
    return { rows, summary: fleetSummary(rows) };
  }, [active, i18n.language, jobs, now, printers, rules, slotSpools]);
}
