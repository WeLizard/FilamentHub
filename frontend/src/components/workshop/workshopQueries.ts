import type { QueryClient } from '@tanstack/react-query';

/** Query key of the workshop's people, shared by every screen that reads it. */
export const WORKSHOP_OVERVIEW_KEY = ['workshop', 'overview'] as const;

/**
 * Someone joined or left: the workshop's printers and spools are everyone's,
 * so every list that shows them is stale.
 */
export async function refreshAfterMembershipChange(queryClient: QueryClient): Promise<void> {
  await Promise.all(
    ['workshop', 'physical-printers', 'physical-printer-detail', 'spools', 'user-spools'].map(
      (key) => queryClient.invalidateQueries({ queryKey: [key] }),
    ),
  );
}
