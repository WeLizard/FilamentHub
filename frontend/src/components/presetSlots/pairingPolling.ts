export function isPairingAccessDenied(error: unknown): boolean {
  const status = (error as { response?: { status?: number } } | null)?.response?.status;
  return status === 401 || status === 403;
}

export function retryPairingStatusQuery(failureCount: number, error: unknown): boolean {
  return !isPairingAccessDenied(error) && failureCount < 1;
}

export function edgePairingRefetchInterval(
  error: unknown,
  status: { pairing_expires_at?: string | null; paired?: boolean; last_observation_at?: string | null } | undefined,
  pollDeadline: number,
  now = Date.now(),
): 5_000 | false {
  if (isPairingAccessDenied(error)) return false;
  const pairingPending = Boolean(
    status?.pairing_expires_at && Date.parse(status.pairing_expires_at) > now,
  );
  const awaitingFirstData = Boolean(status?.paired && !status.last_observation_at);
  return (pairingPending || awaitingFirstData) && now < pollDeadline ? 5_000 : false;
}

export function octoPrintPairingRefetchInterval(
  error: unknown,
  status: { paired?: boolean } | undefined,
  pairingCode: string | null,
  pairingExpiresAt: string | null,
  now = Date.now(),
): 5_000 | false {
  if (isPairingAccessDenied(error)) return false;
  const expiresAtMs = pairingExpiresAt ? Date.parse(pairingExpiresAt) : Number.NaN;
  return pairingCode
    && !status?.paired
    && (Number.isNaN(expiresAtMs) || now < expiresAtMs)
    ? 5_000
    : false;
}
