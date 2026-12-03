export function apiErrorDetail(error: unknown): unknown {
  if (typeof error !== 'object' || error === null || !('response' in error)) {
    return undefined;
  }
  return (error as { response?: { data?: { detail?: unknown } } }).response?.data?.detail;
}

/** The `ERR_*` code of an API error, when the server sent one. */
export function apiErrorCode(error: unknown): string | undefined {
  const detail = apiErrorDetail(error);
  if (typeof detail !== 'object' || detail === null || !('code' in detail)) return undefined;
  const code = (detail as { code?: unknown }).code;
  return typeof code === 'string' ? code : undefined;
}

export function apiErrorStatus(error: unknown): number | undefined {
  if (typeof error !== 'object' || error === null || !('response' in error)) {
    return undefined;
  }
  return (error as { response?: { status?: number } }).response?.status;
}

/** Loose view of an error thrown by the API layer (axios error or plain Error). */
export interface ApiErrorView {
  name?: string;
  code?: string;
  message?: string;
  registrationSucceeded?: boolean;
  /** Set by axios when the request left but no response came back. */
  request?: unknown;
  response?: {
    status?: number;
    data?: { detail?: unknown; message?: string; maintenance_mode?: boolean };
  };
}

/** Read an unknown caught value through the shape the API layer produces. */
export function asApiError(error: unknown): ApiErrorView {
  return typeof error === 'object' && error !== null ? (error as ApiErrorView) : {};
}
