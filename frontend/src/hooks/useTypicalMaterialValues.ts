import { useQuery, type QueryClient } from '@tanstack/react-query';

import { filamentsAPI, type TypicalMaterialValues } from '../api/client';

const TYPICAL_STALE_MS = 10 * 60_000;

const typicalQuery = (materialType: string) => ({
  queryKey: ['material-typical', materialType.trim().toUpperCase()],
  queryFn: ({ signal }: { signal?: AbortSignal }) =>
    filamentsAPI.getTypicalMaterialValues(materialType.trim(), signal),
  staleTime: TYPICAL_STALE_MS,
});

/**
 * Typical density and temperatures of a material type, kept by the site's
 * material reference and the catalog. Forms show them as hints; a value the
 * person never typed is not saved.
 */
export function useTypicalMaterialValues(materialType: string | null | undefined) {
  const type = (materialType ?? '').trim();
  return useQuery({ ...typicalQuery(type), enabled: type !== '' }).data ?? null;
}

/** The same values when a handler needs them right after the person picks a type. */
export async function fetchTypicalMaterialValues(
  queryClient: QueryClient,
  materialType: string,
): Promise<TypicalMaterialValues | null> {
  if (!materialType.trim()) return null;
  try {
    return await queryClient.fetchQuery(typicalQuery(materialType));
  } catch {
    // Without typical values the person fills the temperatures in.
    return null;
  }
}
