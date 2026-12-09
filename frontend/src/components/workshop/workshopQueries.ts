import type { QueryClient } from '@tanstack/react-query';

/** Query keys of the workshop, shared by every screen that shows what it shares. */
export const WORKSHOP_OVERVIEW_KEY = ['workshop', 'overview'] as const;
export const WORKSHOP_PRINTERS_KEY = ['workshop', 'printers'] as const;
export const WORKSHOP_SHELF_KEY = ['workshop', 'shelf'] as const;

/** A printer became shared or personal: every list that shows it is stale. */
export async function refreshAfterSharingChange(queryClient: QueryClient): Promise<void> {
  await Promise.all([
    queryClient.invalidateQueries({ queryKey: ['workshop'] }),
    queryClient.invalidateQueries({ queryKey: ['physical-printers'] }),
    queryClient.invalidateQueries({ queryKey: ['physical-printer-detail'] }),
  ]);
}
