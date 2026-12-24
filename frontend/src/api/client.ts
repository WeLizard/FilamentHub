/** API Client для интеграции с бэкендом */

import type { ContactChannel } from '../utils/deviceLink';
import type { WordSubstitute } from '../utils/wordSubstitutes';
import axios from 'axios';
import type { InternalAxiosRequestConfig } from 'axios';
import type { BrandAnalytics } from '../types/api';
import type { AdminAchievementOverview } from '../types/api';
import type { FilamentColorVariant } from '../types/api';
import type { FilamentCorrectionList, FilamentCorrectionResolution, FilamentCorrectionRequest, FilamentCorrectionStatus } from '../types/api';
import type { CatalogCurationInput, CatalogCurationList, CatalogQuoteCheckReport, CatalogCurationPreview, CatalogCurationProposal, AgentAccessLogList, AgentConnectRequestList, AgentProposal, AgentProposalBatchResult, AgentProposalKind, AgentProposalList, AgentProposalStatus, AgentServiceAccount, AgentServiceAccountCreated, AgentServiceAccountList } from '../types/api';
import type { AccessibleBrand, AdminUserListResponse, AuthMethods, Brand, BrandDuplicatePair, BrandMergePreview, BrandRatingStats, FilamentMergeCandidatesResponse, FilamentDuplicateReviewList, BrandUsage, BrandCountryCell, BrandRepresentative, BrandRepresentativeInvite, BrandRequest, BrandRequestStatus, BrandTeamInvite, BrandTeamRole, BrandTeamWorkspace, Filament, FilamentAdditive, FilamentPackaging, FilamentPropertyClaim, FilamentLine, FilamentImportPreviewResult, FilamentImportResult, FilamentListResponse, FilamentPalettePayload, BrandInvitePublic, BrandInviteAdmin, BrandInviteAcceptResult, BrandInviteBatchPreview, BrandInviteBatchSendResult, FilamentAvailability, CountryAvailability, FilamentCountryCell, FilamentVisualSettings, FilamentReview, FilamentRatingStats, Notification, NotificationFeedResponse, NotificationListResponse, DeletedPresetDecisionFeedResponse, Preset, RecommendedPreset, RecommendedForPrinterResponse, Printer, PrinterProfile, PrintProfile, PrinterRequest, User, Token, RefreshTokenRequest, RefreshTokenResponse, ListResponse, AccountDeletionStats, UserSavedPreset, CalculatorEstimateRequest, CalculatorEstimateResponse, CalculatorProfileResponse, CalculatorProfileUpdate, Feedback, FeedbackDetail, FeedbackListResponse, FeedbackType, PluginDownloadsResponse, WikiCategory, WikiCategoryListResponse, WikiArticle, WikiArticleListResponse, WikiArticleTranslation, WikiFeedbackStats, WikiFeedbackCreate, WikiFeedback, WikiGuideProgressResponse, WikiLanguage, WikiMediaAsset, WikiReviewVerdict, WikiRevision, WikiRevisionListResponse, WikiPublicRevisionListResponse, WikiRevisionStatus, WikiSpace, WikiSpaceKey, EmailThreadDetail, EmailThreadListResponse, EmailThreadStatus, EmailMessage, EmailSenderProfile, EmailLanguage, NotificationCampaignAudience, NotificationCampaignHistoryResponse, NotificationCampaignPreview, NotificationCampaignSendResult, LegalAcceptancePayload, LegalDocument, LegalDocumentType, LegalPack, LegalRequirements, RegistrationPayload, SpoolUsageEvent, OrcaSliceReport, OrcaSliceReportAccepted, OrcaSliceReportInput, OrcaPresetScope, OrcaSchemaObservation, OrcaSchemaObservationListResponse, OrcaSchemaObservationStatus, UnreadCommunicationsCount, CatalogImportDraft, CatalogImportPreview, CatalogImportApplyResponse, CatalogImportHistory } from '../types/api';
import { clearLogoutPending, getCsrfToken, getRefreshToken, getToken, isCookieAuthMode, isJwtAuthMode, isLogoutPending, isOrcaEmbedded, markLogoutPending, removeToken, setRefreshToken, setToken, shouldPersistTokensLocally } from '../utils/auth';
import { isPluginEmbed, reportPluginSessionToPlugin } from '../utils/pluginBridge';
import { downloadBlob } from '../utils/download';
import { currentRequestLanguage } from '../utils/requestLanguage';
import { installDemoTransport } from '../demo/demoTransport';
import { buildGcodeExcerptFormData, type GcodeExcerpt } from '../utils/gcodeExcerpt';
import type { LabelExportOptions, LabelMetadata, LabelPreset, LabelPresetSettings, LabelPreview } from '../types/labels';

const API_BASE_URL = '/api/v1';
const COOKIE_AUTH_MODE = isCookieAuthMode();
const JWT_AUTH_MODE = isJwtAuthMode();
const CSRF_HEADER_NAME = import.meta.env.VITE_AUTH_CSRF_HEADER_NAME || 'X-CSRF-Token';
const canUseCookieSession = (): boolean => COOKIE_AUTH_MODE && !isOrcaEmbedded();

const api = axios.create({
  baseURL: API_BASE_URL,
  withCredentials: canUseCookieSession(),
  headers: {
    'Content-Type': 'application/json',
  },
});

/** Уведомить C++ (OrcaSlicer) о logout — очистить токен в AppConfig */
const notifyCppLogout = () => {
  try {
    if (typeof window !== 'undefined' && window.wx?.postMessage) {
      window.wx.postMessage(JSON.stringify({ command: 'logout' }));
    }
  } catch {
    // Не в контексте OrcaSlicer — игнорируем
  }
};

installDemoTransport(api);

// Добавляем токен в запросы
api.interceptors.request.use((config) => {
  const request = config as RetryableAxiosConfig;
  if (request._authGeneration !== undefined && request._authGeneration !== authGeneration) {
    throw new StaleRefreshResponseError();
  }
  request._authGeneration = authGeneration;
  const token = getToken();
  request._hadSessionCandidate ??= Boolean(token || getRefreshToken()
    || (canUseCookieSession() && getCsrfToken()));
  if (token && JWT_AUTH_MODE) {
    config.headers.Authorization = `Bearer ${token}`;
  }

  const method = (config.method || 'GET').toUpperCase();
  const hasBearer = Boolean(config.headers?.Authorization);
  if (canUseCookieSession() && !hasBearer && ['POST', 'PUT', 'PATCH', 'DELETE'].includes(method)) {
    const csrfToken = getCsrfToken();
    if (csrfToken) {
      config.headers[CSRF_HEADER_NAME] = csrfToken;
    }
  }

  registerReadCancellation(request);
  return config;
});

interface RetryableAxiosConfig extends InternalAxiosRequestConfig {
  _retry?: boolean;
  _authGeneration?: number;
  _hadSessionCandidate?: boolean;
  _readCancellationId?: number;
}

let nextReadCancellationId = 0;
const activeReadRequests = new Map<number, {
  controller: AbortController;
  cleanup: () => void;
}>();

function releaseReadCancellation(config?: RetryableAxiosConfig): void {
  const id = config?._readCancellationId;
  if (id === undefined) return;
  const entry = activeReadRequests.get(id);
  if (!entry) return;
  activeReadRequests.delete(id);
  entry.cleanup();
}

function registerReadCancellation(config: RetryableAxiosConfig): void {
  const method = (config.method || 'GET').toUpperCase();
  if (!['GET', 'HEAD'].includes(method) || config.url?.split('?')[0].startsWith('/auth/oauth/')) return;
  if (config.signal?.aborted) throw new axios.CanceledError();
  const existing = config._readCancellationId === undefined
    ? undefined : activeReadRequests.get(config._readCancellationId);
  if (existing) {
    config.signal = existing.controller.signal;
    return;
  }

  const callerSignal = config.signal;
  const controller = new AbortController();
  const id = ++nextReadCancellationId;
  config._readCancellationId = id;
  const cancel = () => {
    releaseReadCancellation(config);
    controller.abort();
  };
  activeReadRequests.set(id, {
    controller,
    cleanup: () => callerSignal?.removeEventListener?.('abort', cancel),
  });
  callerSignal?.addEventListener?.('abort', cancel, { once: true });
  config.signal = controller.signal;
}

async function withReadCancellationCleanup<T>(
  config: RetryableAxiosConfig | undefined,
  operation: () => Promise<T>,
): Promise<T> {
  try {
    // Await the complete refresh/retry chain before releasing its transport.
    return await operation();
  } finally {
    releaseReadCancellation(config);
  }
}

// Переменная для предотвращения множественных запросов refresh
let refreshingGeneration: number | null = null;
let authGeneration = 0;
let lastExpiredGeneration: number | null = null;
let failedQueue: Array<{
  resolve: (value?: unknown) => void;
  reject: (reason?: unknown) => void;
  config: RetryableAxiosConfig;
  cleanup?: () => void;
}> = [];

const processQueue = (error: unknown, token: string | null = null) => {
  failedQueue.forEach((prom) => {
    prom.cleanup?.();
    if (prom.config._authGeneration !== authGeneration) {
      prom.reject(new StaleRefreshResponseError());
      return;
    }
    if (prom.config.signal?.aborted) {
      prom.reject(new axios.CanceledError());
      return;
    }
    if (error) {
      prom.reject(error);
    } else {
      if (token) {
        prom.config.headers.Authorization = `Bearer ${token}`;
      }
      prom.resolve(api(prom.config));
    }
  });
  
  failedQueue = [];
};

const AUTH_REFRESH_LOCK_NAME = 'filamenthub-auth-refresh';
let refreshRequestPromise: Promise<RefreshTokenResponse> | null = null;
let refreshRequestGeneration: number | null = null;
let localAuthOperationTail: Promise<void> = Promise.resolve();

export class StaleRefreshResponseError extends Error {
  constructor() {
    super('Refresh response belongs to a replaced local session');
    this.name = 'StaleRefreshResponseError';
  }
}

/** Invalidate responses/retries belonging to the preceding account lifecycle. */
export function beginAuthSessionTransition(): void {
  authGeneration += 1;
  processQueue(new StaleRefreshResponseError());
  const precedingReads = [...activeReadRequests.values()];
  activeReadRequests.clear();
  precedingReads.forEach(({ controller, cleanup }) => {
    cleanup();
    controller.abort();
  });
}

export const AUTH_SESSION_EXPIRED_EVENT = 'authSessionExpired';

function expireAuthSession(generation: number, hadSessionCandidate: boolean): void {
  if (generation !== authGeneration) return;
  lastExpiredGeneration = generation;
  removeToken();
  notifyCppLogout();
  beginAuthSessionTransition();
  window.dispatchEvent(new CustomEvent(AUTH_SESSION_EXPIRED_EVENT, {
    detail: { hadSessionCandidate },
  }));
}

async function withCrossTabRefreshLock<T>(operation: () => Promise<T>): Promise<T> {
  if (typeof navigator === 'undefined' || !navigator.locks?.request) {
    return operation();
  }
  return navigator.locks.request(AUTH_REFRESH_LOCK_NAME, operation);
}

export function withAuthSessionLock<T>(operation: () => Promise<T>): Promise<T> {
  const result = localAuthOperationTail.then(
    () => withCrossTabRefreshLock(operation),
    () => withCrossTabRefreshLock(operation),
  );
  localAuthOperationTail = result.then(
    () => undefined,
    () => undefined,
  );
  return result;
}

const responseStatus = (error: unknown): number | undefined =>
  (error as { response?: { status?: number } })?.response?.status;

/** Whether this page holds anything a refresh could be attempted with. */
function canAttemptSessionRefresh(requestedRefreshToken?: string | null): boolean {
  return Boolean(getRefreshToken() || requestedRefreshToken
    || (canUseCookieSession() && getCsrfToken()));
}

async function performSessionRefresh(
  requestedRefreshToken?: string | null,
  generation = authGeneration,
  announceExpiry = true,
): Promise<RefreshTokenResponse> {
  const cookieSessionAvailable = canUseCookieSession();
  const persistedRefreshToken = getRefreshToken();
  // Re-read storage only after acquiring the cross-tab lock.  Another tab may
  // have rotated the family while this caller was waiting.
  const refreshToken = persistedRefreshToken || requestedRefreshToken || null;
  if (!canAttemptSessionRefresh(requestedRefreshToken)) {
    throw new Error('No refresh token available');
  }

  const refreshPayload = refreshToken
    ? ({ refresh_token: refreshToken } as RefreshTokenRequest)
    : undefined;
  const response = await axios.post<RefreshTokenResponse>(
    `${API_BASE_URL}/auth/refresh`,
    refreshPayload,
    {
      baseURL: '',
      withCredentials: cookieSessionAvailable,
      headers: cookieSessionAvailable
        ? (() => {
            const csrfToken = getCsrfToken();
            return csrfToken ? { [CSRF_HEADER_NAME]: csrfToken } : {};
          })()
        : undefined,
    },
  ).catch((error: unknown) => {
    const sameLocalSession = !JWT_AUTH_MODE || !shouldPersistTokensLocally()
      || getRefreshToken() === refreshToken;
    if (announceExpiry && responseStatus(error) === 401 && sameLocalSession) {
      expireAuthSession(generation, true);
    }
    throw error;
  });

  const { access_token, refresh_token: rotatedRefreshToken } = response.data;
  if (!access_token) {
    throw new Error('No access token received from refresh endpoint');
  }

  if (JWT_AUTH_MODE && shouldPersistTokensLocally()) {
    const currentRefreshToken = getRefreshToken();
    const responseStillCurrent =
      currentRefreshToken === refreshToken ||
      (Boolean(rotatedRefreshToken) && currentRefreshToken === rotatedRefreshToken);

    // Compare-and-swap prevents a delayed response from overwriting a newer
    // generation written by another tab.  It also avoids restoring tokens
    // after logout removed the local session while this request was in flight.
    if (!responseStillCurrent) {
      throw new StaleRefreshResponseError();
    }
    if (rotatedRefreshToken && currentRefreshToken !== rotatedRefreshToken) {
      setRefreshToken(rotatedRefreshToken);
    }
    setToken(access_token);
  }

  return response.data;
}

function postLogout(requestedRefreshToken?: string | null) {
  const cookieSessionAvailable = canUseCookieSession();
  const refreshToken = getRefreshToken() || requestedRefreshToken || null;
  const accessToken = getToken();
  const headers: Record<string, string> = {};
  if (accessToken && JWT_AUTH_MODE) {
    headers.Authorization = `Bearer ${accessToken}`;
  } else if (cookieSessionAvailable) {
    const csrfToken = getCsrfToken();
    if (csrfToken) headers[CSRF_HEADER_NAME] = csrfToken;
  }
  return axios.post(
    `${API_BASE_URL}/auth/logout`,
    refreshToken ? { refresh_token: refreshToken } : undefined,
    {
      baseURL: '',
      // The browser finishes a keepalive request after the page is reloaded
      // or its tab is closed; an ordinary one is dropped with the page.
      adapter: 'fetch',
      fetchOptions: { keepalive: true },
      // Unlike XMLHttpRequest, fetch drops same-origin cookies when this is
      // `false`; left unset it sends them, as every other request here does.
      withCredentials: cookieSessionAvailable || undefined,
      headers,
    },
  );
}

/**
 * Have the server close the session. Returns once it is closed or there is
 * nothing left to close; throws when the server could not be asked.
 */
async function closeServerSession(requestedRefreshToken?: string | null): Promise<void> {
  try {
    await postLogout(requestedRefreshToken);
    return;
  } catch (error) {
    if (responseStatus(error) !== 401) throw error;
  }
  // The server refuses a sign-out without a live access token, while the
  // refresh token may still reopen the session (a laptop that just woke up, a
  // tab reopened the next day). Renew once, without announcing an expired
  // session to the person who is leaving, and ask again.
  if (!canAttemptSessionRefresh(requestedRefreshToken)) return;
  try {
    await performSessionRefresh(requestedRefreshToken, authGeneration, false);
  } catch (error) {
    if (responseStatus(error) === 401) return;
    throw error;
  }
  await postLogout(requestedRefreshToken);
}

/**
 * Finish a sign-out that an earlier page started and did not see through.
 * Call before asking the server who is signed in. If the server cannot be
 * reached the mark stays, and the caller must treat the person as signed out.
 */
export async function finishPendingLogout(): Promise<void> {
  if (!isLogoutPending()) return;
  try {
    await authAPI.logout();
  } catch {
    // Still pending: the next page load tries again.
  }
}

/** One refresh request per page and, where supported, one at a time per browser profile. */
export async function refreshAuthSession(
  requestedRefreshToken?: string | null,
): Promise<RefreshTokenResponse> {
  if (refreshRequestPromise && refreshRequestGeneration === authGeneration) {
    return refreshRequestPromise;
  }

  const generation = authGeneration;
  const requestPromise = withAuthSessionLock(() =>
    performSessionRefresh(requestedRefreshToken, generation),
  );
  refreshRequestPromise = requestPromise;
  refreshRequestGeneration = generation;
  try {
    return await requestPromise;
  } finally {
    if (refreshRequestPromise === requestPromise) {
      refreshRequestPromise = null;
      refreshRequestGeneration = null;
    }
  }
}

// Обработка ошибок ответа
api.interceptors.response.use(
  (response) => {
    const request = response.config as RetryableAxiosConfig;
    releaseReadCancellation(request);
    if (request._authGeneration !== undefined && request._authGeneration !== authGeneration) {
      throw new StaleRefreshResponseError();
    }
    return response;
  },
  (error) => withReadCancellationCleanup(error.config, async () => {
    if (error.code === 'ERR_CANCELED' || error.config?.signal?.aborted) {
      return Promise.reject(error);
    }
    const originalRequest = error.config as RetryableAxiosConfig | undefined;
    if (originalRequest?._authGeneration !== undefined && originalRequest._authGeneration !== authGeneration) {
      return Promise.reject(new StaleRefreshResponseError());
    }
    // Network error — no response received (internet down, server unreachable, DNS failure)
    if (!error.response) {
      const isTimeout = error.code === 'ECONNABORTED';
      const code = isTimeout ? 'ERR_REQUEST_TIMEOUT' : 'ERR_NETWORK';
      // Inject structured error so translateApiError can handle it uniformly
      error.response = {
        status: 0,
        statusText: 'Network Error',
        headers: {},
        config: error.config,
        data: { detail: { code } },
      };
      return Promise.reject(error);
    }

    // Проверяем на maintenance mode (503)
    if (error.response?.status === 503 && error.response?.data?.maintenance_mode) {
      // Dispatch custom event для AuthContext
      window.dispatchEvent(new CustomEvent('maintenanceMode', {
        detail: {
          enabled: true,
          message: error.response?.data?.message || 'Site is temporarily unavailable. Maintenance in progress.',
        },
      }));
    }
    
    if (!originalRequest) return Promise.reject(error);
    originalRequest._authGeneration ??= authGeneration;
    const requestGeneration = originalRequest._authGeneration;
    const path = originalRequest.url?.split('?')[0];
    // A mistyped current password, when changing it or deleting the account, says
    // nothing about the session either.
    if (error.response?.status === 401
      && error.response?.data?.detail?.code === 'ERR_WRONG_PASSWORD') {
      return Promise.reject(error);
    }
    // Connector-state rejections share the 401 status but say nothing about the
    // session; refreshing and expiring here would log the user out of the site.
    if (error.response?.status === 401
      && error.response?.data?.detail?.code === 'ERR_PRINTER_BRIDGE_UNAUTHORIZED') {
      return Promise.reject(error);
    }
    
    // Если токен истек или невалидный (401), пытаемся обновить
    // НО: не обрабатываем ошибки авторизации (login/register) - они должны обрабатываться в компонентах
    const isAuthEndpoint = originalRequest?.url?.includes('/auth/login') ||
                            originalRequest?.url?.includes('/auth/register') ||
                            originalRequest?.url?.includes('/auth/refresh') ||
                            originalRequest?.url?.includes('/auth/logout') ||
                            originalRequest?.url?.includes('/auth/oauth/');
    
    // Для /auth/me: если токена нет, это нормально (пользователь не авторизован)
    // Не показываем ошибку в консоли и не пытаемся обновить токен
    const isMeEndpoint = path === '/auth/me';
    const hasToken = Boolean(getToken());
    const cookieSessionAvailable = canUseCookieSession() && Boolean(getCsrfToken());
    
    if (isMeEndpoint && !hasToken && !cookieSessionAvailable) {
      // Токена нет - это нормально, просто возвращаем ошибку без логирования
      return Promise.reject(error);
    }
    
    const shouldTryRefreshForMe = isMeEndpoint && (hasToken || cookieSessionAvailable);

    if (error.response?.status === 401 && originalRequest._retry && !isAuthEndpoint) {
      expireAuthSession(requestGeneration, originalRequest._hadSessionCandidate ?? (hasToken || cookieSessionAvailable));
      return Promise.reject(error);
    }

    // Не обрабатываем повторно запросы, которые уже были повторены
    if (error.response?.status === 401 && !originalRequest._retry && !isAuthEndpoint && (!isMeEndpoint || shouldTryRefreshForMe)) {
      originalRequest._retry = true;
      if (refreshingGeneration === requestGeneration) {
        // Если уже обновляем токен, ждем результата
        return new Promise((resolve, reject) => {
          const entry = { resolve, reject, config: originalRequest, cleanup: () => {} };
          const cancel = () => {
            failedQueue = failedQueue.filter((item) => item !== entry);
            reject(new axios.CanceledError());
          };
          originalRequest.signal?.addEventListener?.('abort', cancel, { once: true });
          entry.cleanup = () => originalRequest.signal?.removeEventListener?.('abort', cancel);
          failedQueue.push(entry);
        });
      }

      refreshingGeneration = requestGeneration;

      const refreshToken = getRefreshToken();
      
      if (!refreshToken && !cookieSessionAvailable) {
        expireAuthSession(requestGeneration, originalRequest._hadSessionCandidate ?? hasToken);
        refreshingGeneration = null;
        return Promise.reject(error);
      }

      try {
        const { access_token } = await refreshAuthSession(refreshToken);
        if (requestGeneration !== authGeneration) throw new StaleRefreshResponseError();
        if (originalRequest.signal?.aborted) throw new axios.CanceledError();
        
        if (!access_token) {
          throw new Error('No access token received from refresh endpoint');
        }

        if (JWT_AUTH_MODE && shouldPersistTokensLocally()) {
          // Обновляем заголовок оригинального запроса
          originalRequest.headers.Authorization = `Bearer ${access_token}`;
          if (isPluginEmbed()) {
            try {
              const pluginSession = await axios.post<{ plugin_token: string }>(
                `${API_BASE_URL}/auth/plugin-session`,
                {},
                {
                  baseURL: '',
                  headers: { Authorization: `Bearer ${access_token}` },
                },
              );
              if (requestGeneration === authGeneration) {
                reportPluginSessionToPlugin(pluginSession.data.plugin_token);
              }
            } catch {
              // Browser auth remains valid; plugin actions will request sign-in.
            }
          }
        } else if (originalRequest.headers?.Authorization) {
          delete originalRequest.headers.Authorization;
        }
        
        if (requestGeneration !== authGeneration) throw new StaleRefreshResponseError();
        // Обрабатываем очередь запросов
        processQueue(null, JWT_AUTH_MODE && shouldPersistTokensLocally() ? access_token : null);
        refreshingGeneration = null;
        
        // Повторяем оригинальный запрос
        return api(originalRequest);
      } catch (refreshError: unknown) {
        if (requestGeneration !== authGeneration) {
          return Promise.reject(lastExpiredGeneration === requestGeneration
            ? refreshError : new StaleRefreshResponseError());
        }
        if ((refreshError as { code?: string })?.code === 'ERR_CANCELED') {
          processQueue(null, getToken());
          refreshingGeneration = null;
          return Promise.reject(refreshError);
        }
        if (refreshError instanceof StaleRefreshResponseError) {
          processQueue(refreshError, null);
          refreshingGeneration = null;
          return Promise.reject(refreshError);
        }
        const currentRefreshToken = getRefreshToken();
        const newerLocalSession = Boolean(
          JWT_AUTH_MODE &&
          shouldPersistTokensLocally() &&
          refreshToken &&
          currentRefreshToken &&
          currentRefreshToken !== refreshToken,
        );
        if (newerLocalSession && getToken()) {
          const currentAccessToken = getToken();
          originalRequest.headers.Authorization = `Bearer ${currentAccessToken}`;
          processQueue(null, currentAccessToken);
          refreshingGeneration = null;
          return api(originalRequest);
        }

        if ((refreshError as { response?: { status?: number } })?.response?.status !== 401) {
          processQueue(refreshError, null);
          refreshingGeneration = null;
          return Promise.reject(refreshError);
        }

        expireAuthSession(requestGeneration, originalRequest._hadSessionCandidate ?? true);
        refreshingGeneration = null;
        return Promise.reject(refreshError);
      }
    }
    
    return Promise.reject(error);
  })
);

// Auth API
export type AccountSessionBrowser = 'chrome' | 'edge' | 'firefox' | 'safari' | 'opera' | 'unknown';
export type AccountSessionOs = 'windows' | 'macos' | 'linux' | 'android' | 'ios' | 'unknown';
export type AccountSessionDeviceType = 'desktop' | 'mobile' | 'tablet' | 'unknown';

export interface AccountSession {
  id: string;
  is_current: boolean;
  created_at: string;
  last_seen_at: string;
  expires_at: string;
  browser: AccountSessionBrowser;
  os: AccountSessionOs;
  device_type: AccountSessionDeviceType;
}

export interface AccountSessionListResponse {
  items: AccountSession[];
  total: number;
  page: number;
  size: number;
  pages: number;
  current_session_id: string;
}

export const workstationKeyAPI = {
  create: async (name: string): Promise<{ id: number; name: string; key: string }> => {
    const response = await api.post('/workstation-keys', { name });
    return response.data;
  },
  revoke: async (keyId: number): Promise<void> => {
    await api.delete(`/workstation-keys/${keyId}`);
  },
};

export type EdgeNodeKind = 'esp_kit' | 'linux' | 'docker' | 'home_assistant';

export interface EdgeNode {
  id: number;
  name: string;
  kind: EdgeNodeKind;
  kit_id: string | null;
  runtime_version: string | null;
  created_at: string;
  last_seen_at: string | null;
  online: boolean;
}

export interface EdgeNodePairing {
  pairing_id: number;
  pairing_code: string;
  expires_at: string;
}

export interface EdgeNodePairingStatus {
  state: 'pending' | 'activated' | 'expired';
  node: EdgeNode | null;
}

export const edgeNodesAPI = {
  list: async (): Promise<EdgeNode[]> => {
    const response = await api.get('/edge/nodes');
    return response.data;
  },
  createPairing: async (
    payload: { name: string; kind: EdgeNodeKind; kit_id?: string; node_id?: number },
  ): Promise<EdgeNodePairing> => {
    const response = await api.post('/edge/nodes/pairing', payload);
    return response.data;
  },
  pairingStatus: async (pairingId: number): Promise<EdgeNodePairingStatus> => {
    const response = await api.get(`/edge/nodes/pairing/${pairingId}`);
    return response.data;
  },
  rename: async (nodeId: number, name: string): Promise<EdgeNode> => {
    const response = await api.patch(`/edge/nodes/${nodeId}`, { name });
    return response.data;
  },
  remove: async (nodeId: number): Promise<void> => {
    await api.delete(`/edge/nodes/${nodeId}`);
  },
};

export const authAPI = {
  register: async (data: RegistrationPayload) => {
    return withAuthSessionLock(async () => {
      const response = await api.post<Token>('/auth/register', data);
      return response.data;
    });
  },

  login: async (data: { email: string; password: string }) => {
    return withAuthSessionLock(async () => {
      const response = await api.post<Token>('/auth/login', data);
      return response.data;
    });
  },

  createPluginSession: async (): Promise<{ plugin_token: string; expires_in: number; token_type: string }> => {
    const response = await api.post('/auth/plugin-session', {});
    return response.data;
  },

  refresh: async (refreshToken?: string | null) => {
    return refreshAuthSession(refreshToken);
  },

  logout: async (refreshToken?: string | null) => {
    // Written before anything asynchronous, so that a page which goes away
    // before the server answers leaves a trace for the next one.
    markLogoutPending();
    await withAuthSessionLock(async () => {
      try {
        await closeServerSession(refreshToken);
        clearLogoutPending();
      } finally {
        // Keep local removal inside the same lock so another tab cannot begin
        // a refresh between the server response and the logout UI update.
        removeToken();
      }
    });
  },

  getAuthMethods: async (): Promise<AuthMethods> => {
    const response = await api.get<AuthMethods>('/auth/methods');
    return response.data;
  },

  getOAuthUrl: async (provider: string) => {
    const response = await api.get<{ url: string; state: string }>(`/auth/oauth/${provider}/url`);
    return response.data;
  },

  oauthCallback: async (provider: string, code: string, state: string) => {
    const response = await api.post<Token>(`/auth/oauth/${provider}/callback`, { code, state });
    return response.data;
  },

  createPluginOAuthFlow: async (provider: 'google' | 'yandex', signal?: AbortSignal) => {
    const response = await api.post<{
      flow_id: string;
      poll_secret: string;
      browser_url: string;
      expires_in: number;
      interval: number;
    }>('/auth/plugin-oauth/flows', { provider }, { signal });
    return response.data;
  },

  pollPluginOAuthFlow: async (flowId: string, pollSecret: string, signal?: AbortSignal) => {
    const response = await api.post<{
      status: 'pending' | 'complete';
      expires_in: number;
      interval: number;
      access_token?: string | null;
      refresh_token?: string | null;
      token_type?: string | null;
      legal_onboarding_required?: boolean | null;
    }>(
      `/auth/plugin-oauth/flows/${encodeURIComponent(flowId)}/poll`,
      { poll_secret: pollSecret },
      { signal },
    );
    return response.data;
  },

  authorizePluginOAuthFlow: async (
    flowId: string,
    provider: 'google' | 'yandex',
  ) => {
    const response = await api.post<{ url: string; state: string; expires_in: number }>(
      `/auth/plugin-oauth/flows/${encodeURIComponent(flowId)}/authorize/${provider}`,
      {},
    );
    return response.data;
  },

  completePluginOAuthFlow: async (
    flowId: string,
    state: string,
  ) => {
    const response = await api.post<{ status: 'authorized'; expires_in: number }>(
      `/auth/plugin-oauth/flows/${encodeURIComponent(flowId)}/complete`,
      { state },
    );
    return response.data;
  },

  failPluginOAuthFlow: async (
    flowId: string,
    state: string,
    error: 'provider_denied' | 'oauth_failed',
  ) => {
    const response = await api.post<{ status: 'failed'; expires_in: number }>(
      `/auth/plugin-oauth/flows/${encodeURIComponent(flowId)}/fail`,
      { state, error },
    );
    return response.data;
  },

  me: async () => {
    const response = await api.get<User>('/auth/me');
    return response.data;
  },

  listSessions: async (
    params: { page: number; size: number },
    signal?: AbortSignal,
  ): Promise<AccountSessionListResponse> => {
    const response = await api.get<AccountSessionListResponse>('/auth/sessions', { params, signal });
    return response.data;
  },

  revokeSession: async (sessionId: string): Promise<{ revoked: boolean; current_session_revoked: boolean }> => {
    const response = await api.delete(`/auth/sessions/${sessionId}`);
    return response.data;
  },

  revokeOtherSessions: async (): Promise<{ revoked_count: number }> => {
    const response = await api.post('/auth/sessions/revoke-others');
    return response.data;
  },

  /** The country this connection appears to come from; a guess for a reader without an account. */
  getReaderCountry: async (): Promise<string | null> => {
    const response = await api.get<{ country: string | null }>('/auth/reader-country');
    return response.data.country;
  },

  getLegalRequirements: async (pack?: LegalPack | null): Promise<LegalRequirements> => {
    const response = await api.get<LegalRequirements>('/auth/legal-requirements', {
      params: pack ? { pack } : undefined,
    });
    return response.data;
  },

  getLegalDocument: async (
    documentType: LegalDocumentType,
    language: string,
    options?: { pack?: LegalPack | null; edition?: string | null },
  ): Promise<LegalDocument> => {
    const response = await api.get<LegalDocument>(`/auth/legal-documents/${documentType}`, {
      params: {
        language,
        ...(options?.pack ? { pack: options.pack } : {}),
        ...(options?.edition ? { edition: options.edition } : {}),
      },
    });
    return response.data;
  },

  acceptLegalDocuments: async (data: LegalAcceptancePayload): Promise<User> => {
    const response = await api.post<User>('/auth/legal-acceptance', data);
    return response.data;
  },

  getMaintenanceStatus: async (): Promise<{ maintenance_mode: boolean; message: string | null }> => {
    const response = await axios.get<{ maintenance_mode?: boolean; maintenance_message?: string | null }>(
      '/health',
      { baseURL: '' }
    );
    return {
      maintenance_mode: Boolean(response.data.maintenance_mode),
      message: response.data.maintenance_message ?? null,
    };
  },

  updateProfile: async (data: Partial<{ username: string; full_name: string | null; country: string | null; password: string; printer_id: number | null; recommend_physical_printer_id: number | null; recommend_printer_profile_id: number | null }>) => {
    const response = await api.patch<User>('/auth/me', data);
    return response.data;
  },

  getPreferences: async (signal?: AbortSignal) => {
    const response = await api.get<import('../types/api').UserPreferences>('/auth/me/preferences', { signal });
    return response.data;
  },

  updatePreferences: async (data: import('../types/api').UserPreferences) => {
    const response = await api.patch<import('../types/api').UserPreferences>('/auth/me/preferences', data);
    return response.data;
  },

  getAccessibleBrands: async (signal?: AbortSignal): Promise<AccessibleBrand[]> => {
    const response = await api.get<AccessibleBrand[]>('/auth/me/brands', { signal });
    return response.data;
  },

  setActiveBrand: async (
    workspace: { brandId: number | null; organizationId?: number | null },
  ): Promise<User> => {
    const response = await api.put<User>('/auth/me/active-brand', {
      brand_id: workspace.brandId,
      organization_id: workspace.organizationId ?? null,
    });
    return response.data;
  },

  uploadAvatar: async (file: File): Promise<User> => {
    const form = new FormData();
    form.append('file', file);
    const response = await api.post<User>('/auth/me/avatar', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
    return response.data;
  },

  getDeletionStats: async (signal?: AbortSignal): Promise<AccountDeletionStats> => {
    const response = await api.get<AccountDeletionStats>('/auth/deletion-stats', { signal });
    return response.data;
  },

  getPresetsStats: async (signal?: AbortSignal): Promise<{ total_presets: number; synced_presets: number }> => {
    const response = await api.get<{ total_presets: number; synced_presets: number }>('/auth/me/presets-stats', { signal });
    return response.data;
  },

  deleteAccount: async (data: { 
    delete_reviews: boolean; 
    release_brand_representation: boolean;
    password_confirm: string;
  }) => {
    await api.delete('/auth/me', {
      data,
    });
  },

  forgotPassword: async (email: string) => {
    const response = await api.post<{ message: string }>('/auth/forgot-password', {
      email,
      language: currentRequestLanguage(),
    });
    return response.data;
  },

  resetPassword: async (token: string, newPassword: string) => {
    const response = await api.post<{ message: string }>('/auth/reset-password', {
      token,
      new_password: newPassword,
    });
    return response.data;
  },

  updateSettings: async (data: {
    allow_filament_presets_import?: boolean;
    allow_filament_presets_export?: boolean;
    allow_printer_profiles_import?: boolean;
    allow_printer_profiles_export?: boolean;
    allow_print_profiles_import?: boolean;
    allow_print_profiles_export?: boolean;
    auto_import_local_presets?: boolean;
    sync_printer_endpoints?: boolean;
  }) => {
    const response = await api.patch<User>('/auth/me/settings', data);
    return response.data;
  },

  updatePassword: async (data: {
    current_password?: string;
    new_password: string;
  }) => {
    const response = await api.patch<User>('/auth/me/password', data);
    return response.data;
  },

  updateEmail: async (data: {
    new_email: string;
    confirmation?: AdminReauthConfirmation | AccountEmailChangeProof;
  }) => {
    const response = await api.patch<{ message: string }>('/auth/me/email', {
      ...data,
      language: currentRequestLanguage(),
    });
    return response.data;
  },

  createEmailChangeChallenge: async (
    newEmail: string,
  ): Promise<AccountEmailChangeChallenge> => {
    const request = () => api.post<AccountEmailChangeChallenge>(
      '/auth/me/email-change/challenges',
      { new_email: newEmail, language: currentRequestLanguage() },
    ).then((response) => response.data);
    try {
      return await request();
    } catch (error) {
      const code = (error as {
        response?: { data?: { detail?: { code?: string } } };
      })?.response?.data?.detail?.code;
      if (code !== 'ERR_EMAIL_CHANGE_SESSION_REQUIRED') throw error;
      await authAPI.refresh();
      return request();
    }
  },

  verifyEmail: async (token: string) => {
    const response = await api.post<{ message: string }>('/auth/verify-email', { token });
    return response.data;
  },

  rejectRegistration: async (token: string) => {
    const response = await api.post<{ message: string }>(`/auth/reject-registration?token=${encodeURIComponent(token)}`);
    return response.data;
  },

  resendVerification: async () => {
    const response = await api.post<{ message: string }>('/auth/resend-verification');
    return response.data;
  },

  confirmEmailChange: async (token: string) => {
    const response = await api.post<ConfirmEmailChangeResponse>(`/auth/confirm-email-change?token=${encodeURIComponent(token)}`);
    return response.data;
  },

  updateUsername: async (data: {
    new_username: string;
  }) => {
    const response = await api.patch<User>('/auth/me/username', data);
    return response.data;
  },
};

export type AdminReauthAction =
  | 'block_user'
  | 'promote_admin'
  | 'demote_admin'
  | 'delete_user'
  | 'change_admin_email';

export interface AdminReauthConfirmation {
  challenge_id: string;
  code: string;
}

export interface AdminReauthChallenge {
  challenge_id: string;
  expires_at: string;
  masked_email: string;
}

export interface AdminReauthChallengeRequest {
  action: AdminReauthAction;
  target_user_id: number;
  delete_reviews?: boolean;
  new_email?: string;
  language?: 'ru' | 'en' | 'zh';
}

export interface ConfirmEmailChangeResponse {
  message: string;
  session_revoked: boolean;
  user_id: number | null;
}

export interface AccountEmailChangeProof {
  challenge_id: string;
  code: string;
}

export interface AccountEmailChangeChallenge {
  challenge_id: string;
  expires_at: string;
  masked_email: string;
}

export const subscriptionAPI = {
  joinWorkshopInterest: async (): Promise<{
    status: string;
    interested_at: string | null;
  }> => {
    const response = await api.post('/subscription/interest');
    return response.data;
  },

  leaveWorkshopInterest: async (): Promise<void> => {
    await api.delete('/subscription/interest');
  },

  /** Where the person stands against the free tier's number of live printers. */
  printerLimit: async (signal?: AbortSignal): Promise<PrinterLimit> =>
    (await api.get<PrinterLimit>('/subscription/printer-limit', { signal })).data,
  markPrinterLimitNoticeSeen: async (): Promise<PrinterLimit> =>
    (await api.post<PrinterLimit>('/subscription/printer-limit/notice-seen')).data,
  adminPrinterLimit: async (signal?: AbortSignal): Promise<PrinterLimitSettings> =>
    (await api.get<PrinterLimitSettings>('/admin/printer-limit', { signal })).data,
  setAdminPrinterLimit: async (settings: PrinterLimitSettings): Promise<PrinterLimitSettings> =>
    (await api.put<PrinterLimitSettings>('/admin/printer-limit', settings)).data,
};

/** "off": nothing is shown. "observe": shown, nothing is restricted. */
export type PrinterLimitMode = 'off' | 'observe';

export interface PrinterLimit {
  mode: PrinterLimitMode;
  free_printers: number;
  live_printers: number;
  over_limit: boolean;
  /** The one-time message is still owed. */
  notice_pending: boolean;
}

export interface PrinterLimitSettings {
  mode: PrinterLimitMode;
  free_printers: number;
}

// ── Family workshop (trial) ──────────────────────────────────────────────────

export type WorkshopRole = 'admin' | 'member';

export interface WorkshopMember {
  id: number;
  user_id: number;
  name: string;
  role: WorkshopRole;
  is_me: boolean;
  joined_at: string;
}

export interface WorkshopInvite {
  id: number;
  email: string;
  role: WorkshopRole;
  expires_at: string;
}

export interface WorkshopPendingInvite {
  id: number;
  invited_by_name: string | null;
  role: WorkshopRole;
  expires_at: string;
}

export interface WorkshopOverview {
  can_create: boolean;
  workshop: {
    id: number;
    my_role: WorkshopRole;
    members: WorkshopMember[];
    invites: WorkshopInvite[];
    limits: { members: number };
  } | null;
  pending_invites: WorkshopPendingInvite[];
}

export const workshopAPI = {
  overview: async (signal?: AbortSignal): Promise<WorkshopOverview> =>
    (await api.get<WorkshopOverview>('/workshop', { signal })).data,
  create: async (): Promise<WorkshopOverview> =>
    (await api.post<WorkshopOverview>('/workshop')).data,
  leave: async (): Promise<void> => {
    await api.delete('/workshop');
  },
  invite: async (email: string, role: WorkshopRole): Promise<WorkshopOverview> =>
    (await api.post<WorkshopOverview>('/workshop/invites', { email, role })).data,
  revokeInvite: async (inviteId: number): Promise<WorkshopOverview> =>
    (await api.delete<WorkshopOverview>(`/workshop/invites/${inviteId}`)).data,
  acceptInvite: async (inviteId: number): Promise<WorkshopOverview> =>
    (await api.post<WorkshopOverview>(`/workshop/invites/${inviteId}/accept`)).data,
  declineInvite: async (inviteId: number): Promise<WorkshopOverview> =>
    (await api.post<WorkshopOverview>(`/workshop/invites/${inviteId}/decline`)).data,
  setMemberRole: async (memberId: number, role: WorkshopRole): Promise<WorkshopOverview> =>
    (await api.patch<WorkshopOverview>(`/workshop/members/${memberId}`, { role })).data,
  removeMember: async (memberId: number): Promise<WorkshopOverview> =>
    (await api.delete<WorkshopOverview>(`/workshop/members/${memberId}`)).data,
  /** Other members' spools that sit in printers the person works with. */
  heldSpools: async (signal?: AbortSignal): Promise<UserSpool[]> =>
    (await api.get<UserSpool[]>('/workshop/held-spools', { signal })).data,
};

export const brandTeamAPI = {
  get: async (brandId: number): Promise<BrandTeamWorkspace> => {
    const response = await api.get<BrandTeamWorkspace>(`/brands/${brandId}/team`);
    return response.data;
  },

  invite: async (brandId: number, payload: {
    email: string;
    role: BrandTeamRole;
    all_brands: boolean;
    send_email: boolean;
  }): Promise<BrandTeamInvite> => {
    const response = await api.post<BrandTeamInvite>(`/brands/${brandId}/team/invites`, payload);
    return response.data;
  },

  revokeInvite: async (brandId: number, inviteId: number): Promise<void> => {
    await api.delete(`/brands/${brandId}/team/invites/${inviteId}`);
  },

  updateMember: async (brandId: number, membershipId: number, payload: {
    role: BrandTeamRole;
    all_brands: boolean;
    brand_ids: number[];
  }): Promise<void> => {
    await api.patch(`/brands/${brandId}/team/members/${membershipId}`, payload);
  },

  removeMember: async (brandId: number, membershipId: number): Promise<void> => {
    await api.delete(`/brands/${brandId}/team/members/${membershipId}`);
  },

  transferOwnership: async (brandId: number, targetMembershipId: number): Promise<void> => {
    await api.post(`/brands/${brandId}/team/transfer`, {
      target_membership_id: targetMembershipId,
    });
  },

  decideJoinRequest: async (
    brandId: number,
    requestId: number,
    status: 'approved' | 'rejected',
    rejectionReason?: string,
  ): Promise<void> => {
    await api.patch(`/brands/${brandId}/team/join-requests/${requestId}`, {
      status,
      rejection_reason: rejectionReason,
    });
  },
};

export const brandRepresentativesAPI = {
  list: async (brandId: number): Promise<BrandRepresentative[]> => {
    const response = await api.get<BrandRepresentative[]>(`/brands/${brandId}/representatives`);
    return response.data;
  },

  invite: async (brandId: number, payload: {
    email: string;
    country: string;
    send_email: boolean;
  }): Promise<BrandRepresentativeInvite> => {
    const response = await api.post<BrandRepresentativeInvite>(
      `/brands/${brandId}/representatives/invites`,
      payload,
    );
    return response.data;
  },

  revoke: async (brandId: number, grantId: number): Promise<void> => {
    await api.delete(`/brands/${brandId}/representatives/${grantId}`);
  },
};

// Brands API
export const brandsAPI = {
  myTerritories: async (brandId: number) => {
    const response = await api.get<{
      brand_id: number;
      is_admin: boolean;
      common_managed_by: string | null;
      can_edit_common: boolean;
      can_edit_filament_common: boolean;
      territories: {
        country: string | null;
        manage_brand_country: boolean;
        manage_filament_country: boolean;
        create_filaments: boolean;
      }[];
    }>(`/brands/${brandId}/my-territories`);
    return response.data;
  },

  countryCells: async (brandId: number) => {
    const response = await api.get<BrandCountryCell[]>(`/brands/${brandId}/country-cells`);
    return response.data;
  },

  createCountryCell: async (brandId: number, data: Partial<BrandCountryCell> & { country: string }) => {
    const response = await api.post<BrandCountryCell>(`/brands/${brandId}/country-cells`, data);
    return response.data;
  },

  updateCountryCell: async (brandId: number, country: string, data: Partial<BrandCountryCell>) => {
    const response = await api.patch<BrandCountryCell>(
      `/brands/${brandId}/country-cells/${country}`,
      data,
    );
    return response.data;
  },
  list: async (params?: { page?: number; size?: number; active_only?: boolean; search?: string }, signal?: AbortSignal) => {
    const response = await api.get<ListResponse<Brand>>('/brands/', { params, signal });
    return response.data;
  },

  get: async (identifier: number | string, includeEmployeesCount?: boolean, country?: string, signal?: AbortSignal) => {
    const response = await api.get<Brand>(`/brands/${encodeURIComponent(String(identifier))}`, {
      signal,
      params: {
        ...(includeEmployeesCount ? { include_employees_count: true } : {}),
        // Страна обязана быть в адресе: общий кеш каталога ключуется вместе со
        // строкой запроса, иначе прогретый ответ отдаст чужие данные.
        ...(country ? { country } : {}),
      },
    });
    return response.data;
  },

  suggestSlug: async (name: string): Promise<string> => {
    const response = await api.get<{ slug: string }>('/brands/slug-suggestion', { params: { name } });
    return response.data.slug;
  },

  create: async (
    data: { name: string; slug?: string; description?: string; website?: string; logo_url?: string },
    confirmSimilar = false,
  ) => {
    const response = await api.post<Brand>('/brands/', data, {
      params: confirmSimilar ? { confirm_similar: true } : undefined,
    });
    return response.data;
  },

  backfillQr: async (brandId: number) => {
    const response = await api.post<{ assigned: number }>(`/brands/${brandId}/backfill-qr`);
    return response.data;
  },

  update: async (id: number, data: { name?: string; description?: string | null; website?: string | null; logo_url?: string | null; logo_bg?: string | null; social_media_urls?: string[] | null; shop_links?: { platform: string; url: string }[] | null; price_hidden?: boolean; currency?: string }) => {
    const response = await api.patch<Brand>(`/brands/${id}`, data);
    return response.data;
  },

  uploadLogo: async (id: number, file: File): Promise<Brand> => {
    const formData = new FormData();
    formData.append('file', file);
    const response = await api.post<Brand>(`/brands/${id}/logo`, formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
    return response.data;
  },

  getUsage: async (id: number): Promise<BrandUsage> => {
    const response = await api.get<BrandUsage>(`/brands/${id}/usage`);
    return response.data;
  },

  getAnalytics: async (id: number): Promise<BrandAnalytics> => {
    const response = await api.get<BrandAnalytics>(`/brands/${id}/analytics`);
    return response.data;
  },
};

// Filaments API
export interface CurrencyRef {
  code: string;
  symbol: string;
  decimals: number;
  rounding_step: number;
  countries: string[];
}

export const currenciesAPI = {
  list: async (): Promise<CurrencyRef[]> => {
    const { data } = await api.get<CurrencyRef[]>('/currencies');
    return data;
  },
};

export const filamentsAPI = {
  countryCells: async (filamentId: number) => {
    const response = await api.get<FilamentCountryCell[]>(`/filaments/${filamentId}/country-cells`);
    return response.data;
  },

  createCountryCell: async (
    filamentId: number,
    data: Partial<FilamentCountryCell> & { country: string },
  ) => {
    const response = await api.post<FilamentCountryCell>(
      `/filaments/${filamentId}/country-cells`,
      data,
    );
    return response.data;
  },

  updateCountryCell: async (
    filamentId: number,
    country: string,
    data: Partial<FilamentCountryCell>,
  ) => {
    const response = await api.patch<FilamentCountryCell>(
      `/filaments/${filamentId}/country-cells/${country}`,
      data,
    );
    return response.data;
  },

  deleteCountryCell: async (filamentId: number, country: string) => {
    await api.delete(`/filaments/${filamentId}/country-cells/${country}`);
  },

  requestCommonEdit: async (filamentId: number, message: string) => {
    const response = await api.post<{ recipients: number; request_id?: number }>(
      `/filaments/${filamentId}/common-edit-request`,
      { message },
    );
    return response.data;
  },

  getMaterialTypes: async (): Promise<string[]> => {
    const response = await api.get<string[]>('/filaments/material-types');
    return response.data;
  },
  /** Typical density and print temperatures of a material type, from the reference and catalog. */
  getTypicalMaterialValues: async (materialType: string, signal?: AbortSignal) => {
    const response = await api.get<TypicalMaterialValues>('/filaments/material-types/typical', {
      params: { material_type: materialType },
      signal,
    });
    return response.data;
  },
  getMaterialTypeGroups: async (params?: { include_reference?: boolean }) => {
    const response = await api.get<import('../types/api').MaterialTypeGroup[]>(
      '/filaments/material-types/groups',
      { params },
    );
    return response.data;
  },
  list: async (params?: {
    page?: number;
    size?: number;
    active_only?: boolean;
    brand_id?: number;
    material_type?: string;
    /** Polymer family: PLA also returns PLA+, PLA HS…; `other` — unrecognised types. */
    material_base?: string;
    printer_id?: number;
    search?: string;
    search_mode?: 'identity' | 'identity_all';
    country?: string;
    color_group?: import('../types/api').FilamentColorGroup;
    multicolor?: boolean;
    /** brand: brands with their matching material counts (`brand_groups`) instead of materials;
     *  family/line: materials kept together by family or line, with `group_counts`. */
    group_by?: 'brand' | 'family' | 'line';
  }, options?: { bypassSharedCache?: boolean; signal?: AbortSignal }) => {
    const response = await api.get<FilamentListResponse>('/filaments/', {
      params,
      signal: options?.signal,
      headers: options?.bypassSharedCache ? { 'Cache-Control': 'no-cache' } : undefined,
    });
    return response.data;
  },

  get: async (id: number, country?: string) => {
    const response = await api.get<Filament>(`/filaments/${id}`, {
      params: country ? { country } : undefined,
    });
    return response.data;
  },

  colorVariants: async (id: number) => {
    const response = await api.get<FilamentColorVariant[]>(`/filaments/${id}/color-variants`);
    return response.data;
  },

  getBySlug: async (brandSlug: string, filamentSlug: string, country?: string) => {
    const response = await api.get<Filament>(
      `/filaments/by-slug/${encodeURIComponent(brandSlug)}/${encodeURIComponent(filamentSlug)}`,
      { params: country ? { country } : undefined },
    );
    return response.data;
  },

  getPresets: async (
    id: number,
    params?: {
      page?: number;
      size?: number;
      is_official?: boolean;
      sort?: 'best' | 'new';
      printer_id?: number;
    },
  ) => {
    const response = await api.get<ListResponse<Preset>>(`/filaments/${id}/presets`, { params });
    return response.data;
  },

  create: async (data: {
    brand_id: number;
    name: string;
    material_type: string;
    visual_settings?: FilamentVisualSettings | null;
    additives?: FilamentAdditive[];
    packagings?: FilamentPackaging[];
    property_claims?: FilamentPropertyClaim[];
    color_name?: string;
    color_hex?: string;
    color_group?: import('../types/api').FilamentColorGroup | null;
    color_group_source?: import('../types/api').FilamentColorGroupSource;
    ral_code?: string | null;
    diameter?: number;
    density?: number;
    drying_required?: boolean | null;
    drying_temperature_c?: number | null;
    drying_duration_hours?: number | null;
    enclosure_requirement?: import('../types/api').FilamentEnclosureRequirement | null;
    chamber_temperature_c?: number | null;
    bed_adhesives?: string[];
    post_processing_chemicals?: import('../types/api').FilamentChemicalGuidance[];
    price_per_kg?: number;
    spool_weight?: number;
    empty_spool_weight_g?: number;
    recommended_nozzle_temp_min?: number;
    recommended_nozzle_temp_max?: number;
    recommended_bed_temp_min?: number;
    recommended_bed_temp_max?: number;
    required_nozzle_hrc?: number;
    description?: string;
    availability?: FilamentAvailability;
    price_display_unit?: 'per_kg' | 'per_spool';
    line_id?: number | null;
    country_cell?: {
      country: string;
      availability: CountryAvailability;
      price: number | null;
      currency: string | null;
      price_display_unit: 'per_kg' | 'per_spool' | null;
      product_url?: string | null;
      purchase_links?: { platform: string; url: string }[] | null;
      market_note?: string | null;
      market_color_name?: string | null;
    };
  }) => {
    const response = await api.post<Filament>('/filaments/', data);
    return response.data;
  },

  update: async (id: number, data: Partial<{
    name?: string;
    material_type?: string;
    color_name?: string;
    color_hex?: string;
    color_group?: import('../types/api').FilamentColorGroup | null;
    color_group_source?: import('../types/api').FilamentColorGroupSource;
    ral_code?: string | null;
    visual_settings?: FilamentVisualSettings | null;
    additives?: FilamentAdditive[];
    packagings?: FilamentPackaging[];
    property_claims?: FilamentPropertyClaim[];
    diameter?: number;
    density?: number;
    drying_required?: boolean | null;
    drying_temperature_c?: number | null;
    drying_duration_hours?: number | null;
    enclosure_requirement?: import('../types/api').FilamentEnclosureRequirement | null;
    chamber_temperature_c?: number | null;
    bed_adhesives?: string[];
    post_processing_chemicals?: import('../types/api').FilamentChemicalGuidance[];
    price_per_kg?: number;
    spool_weight?: number;
    empty_spool_weight_g?: number;
    recommended_nozzle_temp_min?: number;
    recommended_nozzle_temp_max?: number;
    recommended_bed_temp_min?: number;
    recommended_bed_temp_max?: number;
    required_nozzle_hrc?: number;
    description?: string;
    active?: boolean;
    availability?: FilamentAvailability;
    price_display_unit?: 'per_kg' | 'per_spool';
    line_id?: number | null;
  }>) => {
    const response = await api.patch<Filament>(`/filaments/${id}`, data);
    return response.data;
  },

  getMergeCandidates: async (id: number, include?: number): Promise<FilamentMergeCandidatesResponse> => {
    const response = await api.get<FilamentMergeCandidatesResponse>(
      `/filaments/${id}/merge-candidates`,
      include === undefined ? undefined : { params: { include } },
    );
    return response.data;
  },

  /** Corrections are saved together with the merge; a `null` colour field leaves the kept card without it. */
  merge: async (
    id: number,
    targetId: number,
    corrections: { name?: string; color_name?: string | null; color_hex?: string | null } = {},
  ): Promise<Filament> => {
    const response = await api.post<Filament>(`/filaments/${id}/merge`, { target_id: targetId, ...corrections });
    return response.data;
  },

  delete: async (id: number) => {
    await api.delete(`/filaments/${id}`);
  },

  // Reviews
  getReviews: async (id: number, params?: { page?: number; size?: number; active_only?: boolean }) => {
    const response = await api.get<ListResponse<FilamentReview>>(`/filament-reviews/filament/${id}`, { params });
    return response.data;
  },

  getRatingStats: async (id: number) => {
    const response = await api.get<FilamentRatingStats>(`/filament-reviews/filament/${id}/stats`);
    return response.data;
  },
};

// Filament Lines API (группировка вариантов-цвета бренда)
export const filamentLinesAPI = {
  list: async (brandId: number): Promise<FilamentLine[]> => {
    const response = await api.get<FilamentLine[]>('/filament-lines', { params: { brand_id: brandId } });
    return response.data;
  },
  create: async (brandId: number, name: string): Promise<FilamentLine> => {
    const response = await api.post<FilamentLine>('/filament-lines', { name }, { params: { brand_id: brandId } });
    return response.data;
  },
  update: async (id: number, name: string): Promise<FilamentLine> => {
    const response = await api.patch<FilamentLine>(`/filament-lines/${id}`, { name });
    return response.data;
  },
  remove: async (id: number): Promise<void> => {
    await api.delete(`/filament-lines/${id}`);
  },
  createVariants: async (lineId: number, payload: FilamentPalettePayload): Promise<FilamentImportResult> => {
    const response = await api.post<FilamentImportResult>(`/filament-lines/${lineId}/variants`, payload);
    return response.data;
  },
};

// Brand invitations API (admin issues, brands accept)
export const brandInvitesAPI = {
  getByToken: async (token: string): Promise<BrandInvitePublic> => {
    const response = await api.get<BrandInvitePublic>(`/brand-invites/${token}`);
    return response.data;
  },
  accept: async (token: string): Promise<BrandInviteAcceptResult> => {
    const response = await api.post<BrandInviteAcceptResult>(`/brand-invites/${token}/accept`, {});
    return response.data;
  },

  adminCreate: async (payload: {
    email: string;
    target_type: 'new' | 'existing';
    brand_id?: number | null;
    brand_name?: string | null;
    country?: string | null;
    member_role?: 'owner' | 'editor';
    sender_profile?: 'partnerships' | 'pr' | 'transactional';
    language?: EmailLanguage;
    expires_days?: number;
  }): Promise<BrandInviteAdmin> => {
    const response = await api.post<BrandInviteAdmin>('/admin/brand-invites', payload);
    return response.data;
  },
  adminPreviewBatch: async (payload: {
    recipients: string;
    target_type: 'new' | 'existing';
    brand_id?: number | null;
    brand_name?: string | null;
    country?: string | null;
    member_role?: 'owner' | 'editor';
    sender_profile?: 'partnerships' | 'pr' | 'transactional';
    expires_days?: number;
  }): Promise<BrandInviteBatchPreview> => {
    const response = await api.post<BrandInviteBatchPreview>('/admin/brand-invites/batch/preview', payload);
    return response.data;
  },
  adminCreateBatch: async (payload: {
    emails: string[];
    confirmation_token: string;
    target_type: 'new' | 'existing';
    brand_id?: number | null;
    brand_name?: string | null;
    country?: string | null;
    member_role?: 'owner' | 'editor';
    sender_profile?: 'partnerships' | 'pr' | 'transactional';
    language?: EmailLanguage;
    expires_days?: number;
  }): Promise<BrandInviteBatchSendResult> => {
    const response = await api.post<BrandInviteBatchSendResult>('/admin/brand-invites/batch', payload);
    return response.data;
  },
  adminList: async (params: { limit?: number; offset?: number } = {}): Promise<BrandInviteAdmin[]> => {
    const response = await api.get<BrandInviteAdmin[]>('/admin/brand-invites', { params });
    return response.data;
  },
  adminDelete: async (id: number): Promise<void> => {
    await api.delete(`/admin/brand-invites/${id}`);
  },
};

// Filament CSV import API
export const filamentImportAPI = {
  templateUrl: (country?: string | null) => (
    `/api/v1/filament-import/template${country ? `?country=${encodeURIComponent(country)}` : ''}`
  ),
  previewCsv: async (
    brandId: number,
    file: File,
    country?: string | null,
  ): Promise<FilamentImportPreviewResult> => {
    const form = new FormData();
    form.append('file', file);
    const response = await api.post<FilamentImportPreviewResult>('/filament-import/preview', form, {
      params: { brand_id: brandId, ...(country ? { country } : {}) },
      headers: { 'Content-Type': 'multipart/form-data' },
    });
    return response.data;
  },
  importCsv: async (
    brandId: number,
    file: File,
    confirmationToken: string,
    country?: string | null,
  ): Promise<FilamentImportResult> => {
    const form = new FormData();
    form.append('file', file);
    form.append('confirmation_token', confirmationToken);
    const response = await api.post<FilamentImportResult>('/filament-import', form, {
      params: { brand_id: brandId, ...(country ? { country } : {}) },
      headers: { 'Content-Type': 'multipart/form-data' },
    });
    return response.data;
  },
};

// Filament Reviews API
export const filamentReviewsAPI = {
  list: async (filamentId: number, params?: {
    page?: number;
    size?: number;
    active_only?: boolean;
    order_by?: 'created_at' | 'rating' | 'updated_at';
    order_desc?: boolean;
  }) => {
    const response = await api.get<ListResponse<FilamentReview>>(`/filament-reviews/filament/${filamentId}`, { params });
    return response.data;
  },

  get: async (reviewId: number) => {
    const response = await api.get<FilamentReview>(`/filament-reviews/${reviewId}`);
    return response.data;
  },

  getAvailablePresets: async (filamentId: number) => {
    const response = await api.get<{ items: Preset[]; total: number }>(`/filament-reviews/available-presets/${filamentId}`);
    return response.data;
  },

  create: async (data: {
    filament_id: number;
    preset_id?: number | null;
    success: boolean;
    rating: number; // 1.0 - 5.0
    comment?: string | null;
    printer_model?: string | null;
  }) => {
    const response = await api.post<FilamentReview>('/filament-reviews/', data);
    return response.data;
  },

  update: async (reviewId: number, data: Partial<{
    success?: boolean;
    rating?: number;
    comment?: string | null;
    printer_model?: string | null;
    active?: boolean;
  }>) => {
    const response = await api.patch<FilamentReview>(`/filament-reviews/${reviewId}`, data);
    return response.data;
  },

  delete: async (reviewId: number) => {
    await api.delete(`/filament-reviews/${reviewId}`);
  },

  getStats: async (filamentId: number) => {
    const response = await api.get<FilamentRatingStats>(`/filament-reviews/filament/${filamentId}/stats`);
    return response.data;
  },

  /** The brand's average over its rated materials, in one request. */
  getBrandStats: async (brandId: number) => {
    const response = await api.get<BrandRatingStats>(`/filament-reviews/brand/${brandId}/stats`);
    return response.data;
  },

  getMyReviews: async (params?: {
    page?: number;
    size?: number;
    active_only?: boolean;
  }) => {
    const response = await api.get<ListResponse<FilamentReview>>('/filament-reviews/my', { params });
    return response.data;
  },
};

// QR Code API
/** Mirrors backend `QrResolution.public_identity()`; `spool_id` is set only for the owner. */
export interface QrIdentity {
  version: number;
  mode: 'sku' | 'instance';
  issuer: 'user' | 'manufacturer' | null;
  resolution: 'product' | 'product_only' | 'unbound' | 'linked' | 'pending_retirement';
  spool_id: number | null;
}

export interface QrScanResponse {
  filament: Filament;
  qr_identity?: QrIdentity;
  /** Legacy compatibility field. Recognition never saves a preset. */
  preset_added: boolean;
  preset: Preset | null;
  /** Provenance of the material-only candidate selected for the scan. */
  preset_type?: 'official' | 'community' | null;
  /** null means the scan was anonymous or no public preset exists. */
  preset_saved: boolean | null;
  /** Present only when the authenticated user already saved this preset. */
  preset_sync_enabled: boolean | null;
}

const fetchLabelExport = async (path: string, options: LabelExportOptions): Promise<Blob> => {
  try {
    const response = await api.post(path, options, { responseType: 'blob' });
    return response.data;
  } catch (error) {
    if (axios.isAxiosError(error) && error.response?.data instanceof Blob) {
      try {
        error.response.data = JSON.parse(await error.response.data.text());
      } catch {
        /* Keep the original response when it is not JSON. */
      }
    }
    throw error;
  }
};

export const labelsAPI = {
  getDefaultPreset: async (): Promise<LabelPreset | null> => {
    const response = await api.get('/labels/presets/default');
    return response.data;
  },
  saveDefaultPreset: async (
    revision: number | null,
    settings: LabelPresetSettings,
  ): Promise<LabelPreset> => {
    const response = await api.put('/labels/presets/default', { revision, settings });
    return response.data;
  },
  getOrganizationDefaultPreset: async (
    organizationId: number,
    brandId: number,
  ): Promise<LabelPreset | null> => {
    const response = await api.get(
      `/labels/organizations/${organizationId}/brands/${brandId}/presets/default`,
    );
    return response.data;
  },
  saveOrganizationDefaultPreset: async (
    organizationId: number,
    brandId: number,
    revision: number | null,
    settings: LabelPresetSettings,
  ): Promise<LabelPreset> => {
    const response = await api.put(
      `/labels/organizations/${organizationId}/brands/${brandId}/presets/default`,
      { revision, settings },
    );
    return response.data;
  },
  metadata: async (filamentId: number, locale: string): Promise<LabelMetadata> => {
    const response = await api.get(`/labels/filaments/${filamentId}`, { params: { locale } });
    return response.data;
  },
  preview: async (filamentId: number, options: LabelExportOptions, signal?: AbortSignal, page = 1): Promise<LabelPreview> => {
    const response = await api.post(`/labels/filaments/${filamentId}/preview`, options, { signal, params: { page } });
    return response.data;
  },
  download: async (filamentId: number, options: LabelExportOptions): Promise<void> => {
    downloadBlob(
      await fetchLabelExport(`/labels/filaments/${filamentId}/export`, options),
      `label-${filamentId}.${options.format}`,
    );
  },
  exportBlob: async (filamentId: number, options: LabelExportOptions): Promise<Blob> => {
    return fetchLabelExport(`/labels/filaments/${filamentId}/export`, options);
  },
  spoolMetadata: async (spoolId: number, locale: string): Promise<LabelMetadata> => {
    const response = await api.get(`/labels/spools/${spoolId}`, { params: { locale } });
    return response.data;
  },
  spoolPreview: async (spoolId: number, options: LabelExportOptions, signal?: AbortSignal, page = 1): Promise<LabelPreview> => {
    const response = await api.post(`/labels/spools/${spoolId}/preview`, options, { signal, params: { page } });
    return response.data;
  },
  spoolDownload: async (spoolId: number, options: LabelExportOptions): Promise<void> => {
    downloadBlob(
      await fetchLabelExport(`/labels/spools/${spoolId}/export`, options),
      `spool-label-${spoolId}.${options.format}`,
    );
  },
  spoolExportBlob: async (spoolId: number, options: LabelExportOptions): Promise<Blob> => {
    return fetchLabelExport(`/labels/spools/${spoolId}/export`, options);
  },
};

export const qrAPI = {
  // Получить QR-код изображение (URL)
  getQRCodeURL: (filamentId: number, size: number = 300, branded = false): string => {
    const suffix = branded ? '&branded=true' : '';
    return `${API_BASE_URL}/qr/filaments/${filamentId}/qr-code?size=${size}${suffix}`;
  },

  // Скачать QR-код для печати. Вектор уходит в типографию, растр — на этикетку.
  downloadQRCode: async (
    filamentId: number,
    size: number = 600,
    options: { branded?: boolean; format?: 'png' | 'svg' } = {},
  ): Promise<void> => {
    const { branded = false, format = 'png' } = options;
    const response = await api.get(`/qr/filaments/${filamentId}/qr-code/download`, {
      params: { size, format, ...(branded ? { branded: true } : {}) },
      responseType: 'blob',
    });

    const mark = branded ? '-branded' : '';
    const name = format === 'svg'
      ? `qr-code-${filamentId}${mark}.svg`
      : `qr-code-${filamentId}-${size}x${size}${mark}.png`;
    downloadBlob(response.data, name);
  },

  // Регистрация сканирования QR-кода
  scan: async (shortCode: string): Promise<QrScanResponse> => {
    const response = await api.post(`/qr/${shortCode}/scan`);
    return response.data;
  },

};

// Presets API
export const presetsAPI = {
  list: async (params?: {
    page?: number;
    size?: number;
    active_only?: boolean;
    filament_id?: number;
    printer_id?: number;
    is_official?: boolean;
    user_id?: number;
    search?: string;
    ids?: string;
  }) => {
    const response = await api.get<ListResponse<Preset>>('/presets/', { params });
    return response.data;
  },

  get: async (id: number) => {
    const response = await api.get<Preset>(`/presets/${id}`);
    return response.data;
  },

  getDraftAnalysis: async (id: number) => {
    const response = await api.get<import('../types/api').PresetDraftAnalysis>(
      `/presets/${id}/draft-analysis`,
    );
    return response.data;
  },

  getDraftQueue: async (limit = 100) => {
    const response = await api.get<import('../types/api').PresetDraftQueue>(
      '/presets/draft-analyses',
      { params: { limit } },
    );
    return response.data;
  },

  recordDraftEvent: async (
    event_type: 'review_opened' | 'important_field_confirmed' | 'filament_matched_or_created' | 'duplicate_prevented',
  ) => {
    await api.post('/presets/draft-events', { event_type });
  },

  getRecommended: async (filament_id: number) => {
    const response = await api.get<RecommendedPreset>(`/presets/recommended/${filament_id}`);
    return response.data;
  },

  getRecommendedForPrinter: async (printer_id: number, filament_id?: number, limit = 20) => {
    const response = await api.get<RecommendedForPrinterResponse>('/presets/recommended-for-printer', {
      params: { printer_id, filament_id, limit },
    });
    return response.data;
  },

  // Recommendations resolved through the printer→configuration chain. The
  // backend derives the catalog model from the configuration; a physical
  // printer, if given, must belong to the user and be linked to the config.
  getRecommendedForConfiguration: async (params: {
    printer_profile_id: number;
    physical_printer_id?: number | null;
    filament_id?: number;
    limit?: number;
  }) => {
    const response = await api.get<RecommendedForPrinterResponse>(
      '/presets/recommended-for-configuration',
      {
        params: {
          printer_profile_id: params.printer_profile_id,
          physical_printer_id: params.physical_printer_id ?? undefined,
          filament_id: params.filament_id,
          limit: params.limit ?? 20,
        },
      },
    );
    return response.data;
  },

  update: async (id: number, data: Partial<{
    name?: string;
    description?: string;
    is_official?: boolean;
    filament_id?: number | null; // Может быть null для черновиков
    extruder_temp?: number;
    bed_temp?: number;
    flow_rate?: number | null;
    fan_speed?: number | null;
    retraction_length?: number | null;
    retraction_speed?: number | null;
    orcaslicer_settings?: Record<string, unknown> | null;
    rating?: number;
    active?: boolean;
    // УДАЛЕНО: sync_enabled - теперь управляется через user_saved_presets.sync
  }>) => {
    const response = await api.patch<Preset>(`/presets/${id}`, data);
    return response.data;
  },

  create: async (data: {
    filament_id?: number | null; // Может быть null для черновиков
    name: string;
    description?: string;
    is_official: boolean;
    extruder_temp: number;
    bed_temp: number;
    flow_rate?: number;
    fan_speed?: number;
    retraction_length?: number;
    retraction_speed?: number;
    orcaslicer_settings?: Record<string, unknown> | null; // Расширенные параметры OrcaSlicer
    printer_ids?: number[]; // Tested-on printer IDs; recommendation evidence, not restrictions.
  }) => {
    const response = await api.post<Preset>('/presets/', data);
    return response.data;
  },

  createOfficial: async (data: {
    filament_id: number;
    source_preset_id?: number | null;
    name: string;
    description?: string;
    is_official: true;
    extruder_temp: number;
    bed_temp: number;
    flow_rate?: number;
    fan_speed?: number;
    retraction_length?: number;
    retraction_speed?: number;
    orcaslicer_settings?: Record<string, unknown> | null;
    printer_ids?: number[]; // Tested-on printer IDs; recommendation evidence, not restrictions.
  }) => {
    const response = await api.post<Preset>('/presets/official', data);
    return response.data;
  },

  delete: async (id: number) => {
    await api.delete(`/presets/${id}`);
  },

  activate: async (id: number, filament_id: number) => {
    const response = await api.post<Preset>(`/presets/${id}/activate`, { filament_id });
    return response.data;
  },

  /** A private draft with the same settings for another colour of the material. */
  copyForColor: async (id: number, filament_id: number) => {
    const response = await api.post<Preset>(`/presets/${id}/copies`, { filament_id });
    // 200 means the same copy was asked for before and is returned again.
    return { preset: response.data, created: response.status === 201 };
  },

  exportOrcaSlicer: async (id: number): Promise<{ data: unknown; contentDisposition?: string }> => {
    const response = await api.get<unknown>(`/presets/${id}/export/orcaslicer.json`, {
      responseType: 'json',
    });
    return {
      data: response.data,
      contentDisposition: response.headers['content-disposition'] || response.headers['Content-Disposition'],
    };
  },
};

export const achievementsAPI = {
  getMine: async () => {
    const response = await api.get<import('../types/api').AchievementOverview>('/achievements/me');
    return response.data;
  },
  evaluateMine: async () => {
    const response = await api.post<import('../types/api').AchievementOverview>('/achievements/me/evaluate');
    return response.data;
  },
};

// Saved Presets API
export const savedPresetsAPI = {
  list: async (signal?: AbortSignal) => {
    const response = await api.get<{ items: UserSavedPreset[]; total: number }>('/saved-presets/', { signal });
    return response.data;
  },

  save: async (preset_id: number, sync = true) => {
    const response = await api.post<UserSavedPreset>('/saved-presets/', { preset_id, sync });
    return response.data;
  },

  unsave: async (preset_id: number) => {
    await api.delete(`/saved-presets/${preset_id}`);
  },

  toggleSync: async (preset_id: number, sync: boolean) => {
    const response = await api.patch<UserSavedPreset>(`/saved-presets/${preset_id}/sync?sync=${sync}`);
    return response.data;
  },

  updateScope: async (preset_id: number, target_printer_profile_ids: number[]) => {
    const response = await api.patch<UserSavedPreset>(`/saved-presets/${preset_id}/scope`, {
      target_printer_profile_ids,
    });
    return response.data;
  },

  updateVersion: async (
    preset_id: number,
    action: 'select' | 'keep_current',
    version_id: number,
  ) => {
    const response = await api.patch<UserSavedPreset>(`/saved-presets/${preset_id}/version`, {
      action,
      version_id,
    });
    return response.data;
  },
};

// Preset Version History API
export type PresetVersionAuthor = {
  id: number;
  username: string | null;
};

export type PresetVersionListItem = {
  id: number;
  version_number: number;
  label: string;
  label_description: string | null;
  change_source: string;
  restored_from_version_id: number | null;
  parent_version_id: number | null;
  squash_count: number;
  created_at: string;
  updated_at: string;
  created_by: PresetVersionAuthor | null;
};

export type PresetVersionDetail = PresetVersionListItem & {
  snapshot_orcaslicer_settings: Record<string, unknown> | null;
  snapshot_structured: Record<string, unknown>;
};

export type PresetVersionDiffChange = {
  key: string;
  label: string;
  unit: string | null;
  old: string | null;
  new: string | null;
};

export type PresetVersionDiffUnmapped = {
  key: string;
  old: string | null;
  new: string | null;
};

export type PresetVersionDiff = {
  from_version: number;
  to_version: number;
  changes: PresetVersionDiffChange[];
  unmapped_changes: PresetVersionDiffUnmapped[];
  /** Present when the two versions were saved for different materials. */
  material?: { old: string | null; new: string | null } | null;
};

export const presetVersionsAPI = {
  list: async (presetId: number, params?: { labeled_only?: boolean; limit?: number; offset?: number }) => {
    const response = await api.get<{ items: PresetVersionListItem[]; total: number }>(
      `/presets/${presetId}/versions`,
      { params },
    );
    return response.data;
  },

  get: async (presetId: number, versionId: number) => {
    const response = await api.get<PresetVersionDetail>(`/presets/${presetId}/versions/${versionId}`);
    return response.data;
  },

  diff: async (presetId: number, aId: number, bId: number) => {
    const response = await api.get<PresetVersionDiff>(`/presets/${presetId}/versions/${aId}/diff/${bId}`);
    return response.data;
  },

  setLabel: async (presetId: number, versionId: number, label: string, label_description: string | null) => {
    const response = await api.patch<PresetVersionListItem>(
      `/presets/${presetId}/versions/${versionId}`,
      { label, label_description },
    );
    return response.data;
  },

  restore: async (presetId: number, versionId: number) => {
    const response = await api.post<{
      restored_into_version_id: number;
      restored_into_version_number: number;
      restored_from_version_id: number;
    }>(`/presets/${presetId}/versions/${versionId}/restore`);
    return response.data;
  },
};

// Printer Profiles API
type CreatePrinterProfilePayload = {
  name: string;
  slug: string;
  description?: string | null;
  printer_id?: number | null;
  owner_user_id?: number | null;
  vendor?: string | null;
  is_official?: boolean;
  active?: boolean;
  printable_area?: Record<string, number> | string[] | null;
  printable_height_mm?: number | null;
  nozzle_diameters?: number[] | null;
  orcaslicer_settings?: Record<string, unknown> | null;
  extra_metadata?: Record<string, unknown> | null;
  start_gcode?: string | null;
  end_gcode?: string | null;
  notes?: string | null;
};

export const printerProfilesAPI = {
  list: async (params?: {
    page?: number;
    size?: number;
    active_only?: boolean;
    is_official?: boolean;
    printer_id?: number;
    owner_user_id?: number;
    search?: string;
  }, signal?: AbortSignal) => {
    const response = await api.get<ListResponse<PrinterProfile>>('/printer-profiles/', { params, signal });
    return response.data;
  },

  // Fetch all of a user's own configurations across pages (no 100-row truncation).
  listAllOwned: async (ownerUserId: number, signal?: AbortSignal): Promise<PrinterProfile[]> => {
    const size = 100;
    const first = await printerProfilesAPI.list({
      owner_user_id: ownerUserId, page: 1, size, active_only: false,
    }, signal);
    const items = [...first.items];
    for (let page = 2; page <= first.pages; page += 1) {
      const next = await printerProfilesAPI.list({
        owner_user_id: ownerUserId, page, size, active_only: false,
      }, signal);
      items.push(...next.items);
    }
    return items;
  },

  get: async (id: number, signal?: AbortSignal) => {
    const response = await api.get<PrinterProfile>(`/printer-profiles/${id}`, { signal });
    return response.data;
  },

  create: async (data: CreatePrinterProfilePayload) => {
    const response = await api.post<PrinterProfile>('/printer-profiles/', data);
    return response.data;
  },

  update: async (id: number, data: Partial<CreatePrinterProfilePayload>) => {
    const response = await api.patch<PrinterProfile>(`/printer-profiles/${id}`, data);
    return response.data;
  },

  delete: async (id: number) => {
    await api.delete(`/printer-profiles/${id}`);
  },

  exportOrcaSlicer: async (id: number): Promise<Blob> => {
    const response = await api.get<Blob>(`/printer-profiles/${id}/export/orcaslicer.json`, {
      responseType: 'blob',
    });
    return response.data;
  },

  listAllForPrinter: async (printerId: number, signal?: AbortSignal): Promise<PrinterProfile[]> => {
    const size = 100;
    const first = await printerProfilesAPI.list({
      printer_id: printerId,
      page: 1,
      size,
      active_only: true,
    }, signal);
    const items = [...first.items];
    for (let page = 2; page <= first.pages; page += 1) {
      const next = await printerProfilesAPI.list({
        printer_id: printerId,
        page,
        size,
        active_only: true,
      }, signal);
      items.push(...next.items);
    }
    return items;
  },
};

// Print Profiles API
type CreatePrintProfilePayload = {
  name: string;
  slug: string;
  description?: string | null;
  category?: string | null;
  owner_user_id?: number | null;
  is_official?: boolean;
  active?: boolean;
  source?: string;
  vendor?: string | null;
  setting_id?: string | null;
  quality_tier?: string | null;
  default_nozzle?: string | null;
  layer_height_mm?: number | null;
  printer_profile_ids?: number[] | null;
  compatible_printers?: string[] | null;
  compatible_filaments?: string[] | null;
  orcaslicer_settings?: Record<string, unknown>;
  extra_metadata?: Record<string, unknown> | null;
  notes?: string | null;
};

export const printProfilesAPI = {
  list: async (params?: {
    page?: number;
    size?: number;
    active_only?: boolean;
    is_official?: boolean;
    owner_user_id?: number;
    printer_profile_ids?: number[];
    search?: string;
    category?: string;
  }, signal?: AbortSignal) => {
    const response = await api.get<ListResponse<PrintProfile>>('/print-profiles/', {
      params,
      signal,
      paramsSerializer: { indexes: null },
    });
    return response.data;
  },

  get: async (id: number) => {
    const response = await api.get<PrintProfile>(`/print-profiles/${id}`);
    return response.data;
  },

  create: async (data: CreatePrintProfilePayload) => {
    const response = await api.post<PrintProfile>('/print-profiles/', data);
    return response.data;
  },

  update: async (id: number, data: Partial<CreatePrintProfilePayload>) => {
    const response = await api.patch<PrintProfile>(`/print-profiles/${id}`, data);
    return response.data;
  },

  delete: async (id: number) => {
    await api.delete(`/print-profiles/${id}`);
  },

  exportOrcaSlicer: async (id: number): Promise<Blob> => {
    const response = await api.get<Blob>(`/print-profiles/${id}/export/orcaslicer.json`, {
      responseType: 'blob',
    });
    return response.data;
  },

  listAllOwned: async (ownerUserId: number, signal?: AbortSignal): Promise<PrintProfile[]> => {
    const size = 100;
    const first = await printProfilesAPI.list({
      owner_user_id: ownerUserId, page: 1, size, active_only: false,
    }, signal);
    const items = [...first.items];
    for (let page = 2; page <= first.pages; page += 1) {
      const next = await printProfilesAPI.list({
        owner_user_id: ownerUserId, page, size, active_only: false,
      }, signal);
      items.push(...next.items);
    }
    return items;
  },

  listAllForConfigurations: async (
    printerProfileIds: number[],
    signal?: AbortSignal,
  ): Promise<PrintProfile[]> => {
    const ids = Array.from(new Set(printerProfileIds)).sort((left, right) => left - right);
    if (ids.length === 0) return [];
    const size = 100;
    const first = await printProfilesAPI.list({
      printer_profile_ids: ids,
      page: 1,
      size,
      active_only: true,
    }, signal);
    const items = [...first.items];
    for (let page = 2; page <= first.pages; page += 1) {
      const next = await printProfilesAPI.list({
        printer_profile_ids: ids,
        page,
        size,
        active_only: true,
      }, signal);
      items.push(...next.items);
    }
    return items.filter((profile) => {
      const instantiation = profile.orcaslicer_settings?.instantiation;
      return instantiation !== false && instantiation !== 'false';
    });
  },

};

// Printers API
export const printersAPI = {
  list: async (params?: {
    page?: number;
    size?: number;
    active_only?: boolean;
    manufacturer?: string;
    search?: string;
    ids?: number[];
  }, signal?: AbortSignal) => {
    const response = await api.get<ListResponse<Printer>>('/printers/', {
      params,
      signal,
      // FastAPI reads a repeated query parameter, not the bracketed form axios
      // produces for arrays by default.
      paramsSerializer: { indexes: null },
    });
    return response.data;
  },

  get: async (id: number) => {
    const response = await api.get<Printer>(`/printers/${id}`);
    return response.data;
  },

};

// Calculator API
// Brand Requests API
export const brandRequestsAPI = {
  create: async (data: {
    request_type: 'join' | 'create' | 'representative';
    claim_scope?: 'catalog_only' | 'brand' | 'representative';
    country?: string;
    organization_name?: string;
    brand_id?: number;
    new_brand_name?: string;
    new_brand_slug?: string;
    new_brand_description?: string;
    new_brand_website?: string;
    message?: string;
    company_email?: string;
    company_website?: string;
    social_media_urls?: string[];
    proof_text: string;
    proof_files?: string[];
  }) => {
    const response = await api.post<BrandRequest>('/brand-requests/', data);
    return response.data;
  },

  getMy: async () => {
    const response = await api.get<BrandRequest[]>('/brand-requests/my');
    return response.data;
  },

  get: async (id: number) => {
    const response = await api.get<BrandRequest>(`/brand-requests/${id}`);
    return response.data;
  },

  cancel: async (id: number) => {
    await api.delete(`/brand-requests/${id}`);
  },

  verifySite: async (requestId: number) => {
    const response = await api.post<BrandRequest>(`/brand-requests/${requestId}/verify-site`);
    return response.data;
  },

  uploadFile: async (requestId: number, file: File) => {
    const formData = new FormData();
    formData.append('file', file);
    const response = await api.post<BrandRequest>(`/brand-requests/${requestId}/upload`, formData, {
      headers: {
        'Content-Type': 'multipart/form-data',
      },
    });
    return response.data;
  },

  deleteFile: async (requestId: number, filePath: string) => {
    const response = await api.delete<BrandRequest>(`/brand-requests/${requestId}/files/${encodeURIComponent(filePath)}`);
    return response.data;
  },
};

/** Verification proof files (brand/printer requests) — served via authed endpoints, not public /uploads */
export const proofFilesAPI = {
  // filePath format: "brand_requests/{id}/{file}" or "printer_requests/{id}/{file}"
  getObjectUrl: async (filePath: string): Promise<string> => {
    return URL.createObjectURL(await proofFilesAPI._fetchProof(filePath));
  },

  _fetchProof: async (filePath: string): Promise<Blob> => {
    const match = filePath.replace(/^\/+/, '').match(/^(brand_requests|printer_requests)\/(\d+)\/([^/]+)$/);
    if (!match) {
      throw new Error(`Invalid proof file path: ${filePath}`);
    }
    const resource = match[1] === 'brand_requests' ? 'brand-requests' : 'printer-requests';
    const response = await api.get<Blob>(`/${resource}/${match[2]}/proof/${encodeURIComponent(match[3])}`, {
      responseType: 'blob',
    });
    return response.data;
  },

  download: async (filePath: string, fileName: string): Promise<void> => {
    downloadBlob(await proofFilesAPI._fetchProof(filePath), fileName);
  },
};

export const calculatorAPI = {

  estimate: async (data: CalculatorEstimateRequest) => {
    const response = await api.post<CalculatorEstimateResponse>('/calculator/estimate', data);
    return response.data;
  },

  preflight: async (data: import('../types/api').CalculatorPreflightRequest) => {
    const response = await api.post<import('../types/api').CalculatorPreflightResponse>('/calculator/preflight', data);
    return response.data;
  },

  parseGcodeExcerpt: async (
    excerpt: GcodeExcerpt,
    signal?: AbortSignal,
  ): Promise<{ jobs: import('../types/api').CalculatorGcodeParseResponse[] }> => {
    const response = await api.post<{ jobs: import('../types/api').CalculatorGcodeParseResponse[] }>(
      '/calculator/gcode-excerpts/parse',
      buildGcodeExcerptFormData(excerpt),
      { headers: { 'Content-Type': 'multipart/form-data' }, signal },
    );
    return response.data;
  },

  listHistory: async (
    params?: { page?: number; size?: number; cursor?: string | null },
    signal?: AbortSignal,
  ) => {
    const response = await api.get<import('../types/api').CalculatorHistoryListResponse>(
      '/calculator/history',
      { params, signal },
    );
    return response.data;
  },

  listHistoryFeed: async (
    params?: { limit?: number; cursor?: string | null },
    signal?: AbortSignal,
  ) => {
    const response = await api.get<import('../types/api').CalculatorHistoryFeedResponse>(
      '/calculator/history/feed',
      { params, signal },
    );
    return response.data;
  },

  getHistory: async (entryId: number, signal?: AbortSignal) => {
    const response = await api.get<import('../types/api').CalculatorHistoryEntry>(
      `/calculator/history/${entryId}`,
      { signal },
    );
    return response.data;
  },

  saveHistory: async (data: import('../types/api').CalculatorHistoryEntryCreate) => {
    const response = await api.post<import('../types/api').CalculatorHistoryEntry>('/calculator/history', data);
    return response.data;
  },

  deleteHistory: async (entryId: number) => {
    await api.delete(`/calculator/history/${entryId}`);
  },

  getProfile: async () => {
    const response = await api.get<CalculatorProfileResponse>('/calculator/profile');
    return response.data;
  },

  updateProfile: async (data: CalculatorProfileUpdate) => {
    const response = await api.put<CalculatorProfileResponse>('/calculator/profile', data);
    return response.data;
  },

  resetProfileDefaults: async () => {
    const response = await api.post<CalculatorProfileResponse>('/calculator/profile/reset-defaults');
    return response.data;
  },

  shareQuote: async (data: import('../types/api').SharedQuoteCreate) => {
    const response = await api.post<import('../types/api').SharedQuoteResponse>('/calculator/quote/share', data);
    return response.data;
  },

  downloadQuotePdf: async (data: import('../types/api').SharedQuoteCreate) => {
    downloadBlob(await calculatorAPI.getQuotePdfBlob(data), `${data.title || 'quote'}.pdf`);
  },

  getQuotePdfBlob: async (data: import('../types/api').SharedQuoteCreate): Promise<Blob> => {
    const response = await api.post('/calculator/quote/pdf', data, { responseType: 'blob' });
    return response.data as Blob;
  },
};

export const crmAPI = {
  getSummary: async () => {
    const response = await api.get<import('../types/api').CrmWorkspaceSummary>('/crm/summary');
    return response.data;
  },

  listCustomers: async (params?: { search?: string; include_archived?: boolean; page?: number; size?: number }) => {
    const response = await api.get<{ items: import('../types/api').CrmCustomer[]; total: number }>('/crm/customers', { params });
    return response.data;
  },

  createCustomer: async (data: import('../types/api').CrmCustomerCreate) => {
    const response = await api.post<import('../types/api').CrmCustomer>('/crm/customers', data);
    return response.data;
  },

  updateCustomer: async (customerId: number, data: import('../types/api').CrmCustomerUpdate) => {
    const response = await api.patch<import('../types/api').CrmCustomer>(`/crm/customers/${customerId}`, data);
    return response.data;
  },

  listQuotes: async (params?: { status?: import('../types/api').CrmQuoteStatus; search?: string; page?: number; size?: number }) => {
    const response = await api.get<{ items: import('../types/api').CrmQuote[]; total: number }>('/crm/quotes', { params });
    return response.data;
  },

  getQuote: async (quoteId: number) => {
    const response = await api.get<import('../types/api').CrmQuoteDetail>(`/crm/quotes/${quoteId}`);
    return response.data;
  },

  createQuote: async (data: import('../types/api').CrmQuoteCreate) => {
    const response = await api.post<import('../types/api').CrmQuoteDetail>('/crm/quotes', data);
    return response.data;
  },

  updateQuote: async (quoteId: number, data: { title?: string; customer_id?: number | null; valid_until?: string | null }) => {
    const response = await api.patch<import('../types/api').CrmQuoteDetail>(`/crm/quotes/${quoteId}`, data);
    return response.data;
  },

  createQuoteVersion: async (quoteId: number, data: import('../types/api').CrmQuoteVersionPayload) => {
    const response = await api.post<import('../types/api').CrmQuoteDetail>(`/crm/quotes/${quoteId}/versions`, data);
    return response.data;
  },

  updateDraftQuote: async (quoteId: number, data: import('../types/api').CrmDraftQuoteUpdate) => {
    const response = await api.put<import('../types/api').CrmQuoteDetail>(`/crm/quotes/${quoteId}/draft`, data);
    return response.data;
  },

  updateQuoteStatus: async (quoteId: number, status: import('../types/api').CrmQuoteStatus) => {
    const response = await api.post<import('../types/api').CrmQuoteDetail>(`/crm/quotes/${quoteId}/status`, { status });
    return response.data;
  },

  shareQuote: async (quoteId: number) => {
    const response = await api.post<import('../types/api').SharedQuoteResponse>(`/crm/quotes/${quoteId}/share`);
    return response.data;
  },

  createOrder: async (data: import('../types/api').CrmOrderCreate) => {
    const { data: response } = await api.post<import('../types/api').CrmOrder>('/crm/orders', data);
    return response;
  },
  listOrders: async (params?: { status?: import('../types/api').CrmOrderStatus; search?: string; page?: number; size?: number }) => {
    const response = await api.get<{ items: import('../types/api').CrmOrder[]; total: number }>('/crm/orders', { params });
    return response.data;
  },

  updateOrder: async (orderId: number, data: { status?: import('../types/api').CrmOrderStatus; due_date?: string | null; note?: string | null }) => {
    const response = await api.patch<import('../types/api').CrmOrder>(`/crm/orders/${orderId}`, data);
    return response.data;
  },

  replaceOrderReservations: async (
    orderId: number,
    items: import('../types/api').CrmOrderSpoolReservationCreate[],
  ) => {
    const response = await api.put<import('../types/api').CrmOrder>(
      `/crm/orders/${orderId}/reservations`,
      { items },
    );
    return response.data;
  },
};

// ==================== Admin API ====================

export interface AdminMaintenanceInfo {
  enabled: boolean;
  message: string | null;
}

export interface AdminCalculatorSettings {
  paywall_enforced: boolean;
  trial_days: number | null;
  profile_defaults: import('../types/api').CalculatorProfileDefaults;
  counts?: { trialing: number; active: number };
}

export const adminAPI = {
  createReauthChallenge: async (
    data: AdminReauthChallengeRequest,
  ): Promise<AdminReauthChallenge> => {
    const request = () => api.post<AdminReauthChallenge>('/admin/reauth/challenges', {
      ...data,
      language: data.language ?? currentRequestLanguage(),
    }).then((response) => response.data);
    try {
      return await request();
    } catch (error) {
      const code = (error as {
        response?: { data?: { detail?: { code?: string } } };
      })?.response?.data?.detail?.code;
      if (code !== 'ERR_ADMIN_CONFIRMATION_SESSION_REQUIRED') throw error;
      await authAPI.refresh();
      return request();
    }
  },

  getMaintenance: async (): Promise<AdminMaintenanceInfo> => {
    const response = await api.get<AdminMaintenanceInfo>('/admin/maintenance');
    return response.data;
  },

  updateMaintenance: async (
    enabled: boolean,
    message: string | null,
  ): Promise<AdminMaintenanceInfo> => {
    const response = await api.post<{ maintenance_mode: AdminMaintenanceInfo }>('/admin/maintenance', {
      enabled,
      message,
    });
    return response.data.maintenance_mode;
  },

  listOrcaSchemaObservations: async (params?: {
    page?: number;
    size?: number;
    status?: OrcaSchemaObservationStatus;
    scope?: OrcaPresetScope;
    search?: string;
  }): Promise<OrcaSchemaObservationListResponse> => {
    const response = await api.get<OrcaSchemaObservationListResponse>(
      '/admin/orca-schema-observations',
      { params },
    );
    return response.data;
  },

  updateOrcaSchemaObservation: async (
    observationId: number,
    status: OrcaSchemaObservationStatus,
  ): Promise<OrcaSchemaObservation> => {
    const response = await api.patch<OrcaSchemaObservation>(
      `/admin/orca-schema-observations/${observationId}`,
      { status },
    );
    return response.data;
  },

  // Printer catalog: data sources (OrcaSlicer is one source; PrusaSlicer/Cura/Bambu may follow)
  getCatalogSourceOrcaInfo: async (): Promise<{
    bundle: {
      exists: boolean;
      path: string;
      size_mb: number | null;
      vendor_count: number | null;
      source: {
        repository: string;
        ref: string;
        commit: string;
        profiles_commit?: string;
        commit_date: string;
        profiles_tree?: string | null;
      } | null;
    };
    catalog: { printers_total: number; printers_system: number };
  }> => {
    const response = await api.get('/admin/catalog/sources/orca/info');
    return response.data;
  },

  importCatalogSourceOrca: async (): Promise<{
    summary: Record<string, number>;
    catalog: { printers_total: number; printers_system: number };
  }> => {
    const response = await api.post('/admin/catalog/sources/orca/import');
    return response.data;
  },

  // Brand Requests
  listBrandRequests: async (params?: { page?: number; size?: number; status?: BrandRequestStatus }): Promise<ListResponse<BrandRequest>> => {
    const response = await api.get<ListResponse<BrandRequest>>('/admin/brand-requests', { params });
    return response.data;
  },
  
  getBrandRequest: async (id: number): Promise<BrandRequest> => {
    const response = await api.get<BrandRequest>(`/admin/brand-requests/${id}`);
    return response.data;
  },
  
  deleteBrandRequest: async (id: number): Promise<void> => {
    await api.delete(`/admin/brand-requests/${id}`);
  },
  
  updateBrandRequest: async (id: number, data: { status: BrandRequestStatus; rejection_reason?: string }): Promise<BrandRequest> => {
    const response = await api.patch<BrandRequest>(`/admin/brand-requests/${id}`, data);
    return response.data;
  },

  // Brands
  listBrands: async (params?: { 
    page?: number; 
    size?: number; 
    verified?: boolean | null;
    active_only?: boolean;
    search?: string;
  }): Promise<{ items: Brand[]; total: number; page: number; size: number; pages: number }> => {
    const response = await api.get<{ items: Brand[]; total: number; page: number; size: number; pages: number }>('/admin/brands', { params });
    return response.data;
  },

  updateBrand: async (id: number, data: {
    name?: string;
    description?: string | null;
    website?: string | null;
    logo_url?: string | null;
    logo_bg?: string | null;
    verified?: boolean;
    active?: boolean;
  }): Promise<Brand> => {
    const response = await api.patch<Brand>(`/admin/brands/${id}`, data);
    return response.data;
  },

  renameBrandSlug: async (
    id: number,
    data: { slug: string; expected_current_slug: string },
  ): Promise<Brand> => {
    const response = await api.post<Brand>(`/admin/brands/${id}/slug`, data);
    return response.data;
  },

  getBrandDuplicates: async (): Promise<BrandDuplicatePair[]> => {
    const response = await api.get<BrandDuplicatePair[]>('/admin/brands/duplicates');
    return response.data;
  },

  getBrandMergePreview: async (sourceId: number, targetId: number): Promise<BrandMergePreview> => {
    const response = await api.get<BrandMergePreview>(`/admin/brands/${sourceId}/merge-preview`, {
      params: { target_id: targetId },
    });
    return response.data;
  },

  mergeBrand: async (
    sourceId: number,
    data: {
      target_id: number;
      filament_pairs: { source_filament_id: number; target_filament_id: number }[];
      field_choices?: Record<string, 'source' | 'target'>;
    },
  ): Promise<Brand> => {
    const response = await api.post<Brand>(`/admin/brands/${sourceId}/merge`, data);
    return response.data;
  },

  uploadBrandLogo: async (brandId: number, file: File): Promise<Brand> => {
    const formData = new FormData();
    formData.append('file', file);
    const response = await api.post<Brand>(`/admin/brands/${brandId}/logo`, formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
    return response.data;
  },

  // Printers
  createPrinter: async (data: {
    name: string;
    manufacturer: string;
    model: string;
    slug: string;
    model_id?: string;
    family?: string;
    technology?: string;
    vendor?: string;
    description?: string;
    build_volume_x?: number;
    build_volume_y?: number;
    build_volume_z?: number;
    nozzle_diameter?: number;
    nozzle_options?: number[];
    max_extruder_temp?: number;
    max_bed_temp?: number;
    default_materials?: string[];
    extra_metadata?: Record<string, unknown>;
    image_url?: string;
  }): Promise<Printer> => {
    const response = await api.post<Printer>('/admin/printers', data);
    return response.data;
  },

  updatePrinter: async (id: number, data: {
    name?: string;
    manufacturer?: string;
    model?: string;
    slug?: string;
    model_id?: string;
    family?: string;
    technology?: string;
    vendor?: string;
    description?: string;
    build_volume_x?: number;
    build_volume_y?: number;
    build_volume_z?: number;
    nozzle_diameter?: number;
    nozzle_options?: number[];
    max_extruder_temp?: number;
    max_bed_temp?: number;
    default_materials?: string[];
    extra_metadata?: Record<string, unknown>;
    image_url?: string;
    active?: boolean;
  }): Promise<Printer> => {
    const response = await api.patch<Printer>(`/admin/printers/${id}`, data);
    return response.data;
  },

  deletePrinter: async (id: number): Promise<void> => {
    await api.delete(`/admin/printers/${id}`);
  },

  // Printer Requests
  listPrinterRequests: async (params?: { 
    page?: number; 
    size?: number; 
    status?: 'pending' | 'approved' | 'rejected';
  }): Promise<{ items: PrinterRequest[]; total: number }> => {
    const response = await api.get<{ items: PrinterRequest[]; total: number }>('/admin/printer-requests', { params });
    return response.data;
  },

  getPrinterRequest: async (id: number): Promise<PrinterRequest> => {
    const response = await api.get<PrinterRequest>(`/admin/printer-requests/${id}`);
    return response.data;
  },

  updatePrinterRequest: async (id: number, data: { 
    status: 'pending' | 'approved' | 'rejected'; 
    rejection_reason?: string;
  }): Promise<PrinterRequest> => {
    const response = await api.patch<PrinterRequest>(`/admin/printer-requests/${id}`, data);
    return response.data;
  },

  verifyBrand: async (brandId: number): Promise<Brand> => {
    const response = await api.post<Brand>(`/admin/brands/${brandId}/verify`);
    return response.data;
  },
  
  unverifyBrand: async (brandId: number): Promise<Brand> => {
    const response = await api.post<Brand>(`/admin/brands/${brandId}/unverify`);
    return response.data;
  },

  // Presets
  listPendingPresets: async (params?: { page?: number; size?: number }): Promise<Preset[]> => {
    const response = await api.get<Preset[]>('/admin/presets/pending', { params });
    return response.data;
  },

  countPendingPresets: async (): Promise<{ pending_count: number }> => {
    const response = await api.get<{ pending_count: number }>('/admin/presets/pending/count');
    return response.data;
  },

  countFilamentDuplicates: async (): Promise<{ pending_count: number }> => {
    const response = await api.get<{ pending_count: number }>('/admin/filaments/duplicates/count');
    return response.data;
  },

  listFilamentDuplicates: async (params?: { page?: number; size?: number }): Promise<FilamentDuplicateReviewList> => {
    const response = await api.get<FilamentDuplicateReviewList>('/admin/filaments/duplicates', { params });
    return response.data;
  },

  dismissFilamentDuplicate: async (reviewId: number): Promise<void> => {
    await api.post(`/admin/filaments/duplicates/${reviewId}/dismiss`);
  },

  scanFilamentDuplicates: async (): Promise<{ added: number }> => {
    const response = await api.post<{ added: number }>('/admin/filaments/duplicates/scan');
    return response.data;
  },

  countUnreadCommunications: async (): Promise<UnreadCommunicationsCount> => {
    const response = await api.get<UnreadCommunicationsCount>('/admin/communications/unread/count');
    return response.data;
  },
  
  approvePreset: async (presetId: number): Promise<Preset> => {
    const response = await api.post<Preset>(`/admin/presets/${presetId}/approve`);
    return response.data;
  },
  
  rejectPreset: async (presetId: number, reason: string): Promise<Preset> => {
    const response = await api.post<Preset>(`/admin/presets/${presetId}/reject`, null, {
      params: { reason },
    });
    return response.data;
  },

  enrichDraftPresets: async (): Promise<{ total: number; enriched: number; skipped: number; errors: number }> => {
    const response = await api.post<{ total: number; enriched: number; skipped: number; errors: number }>(
      '/admin/presets/enrich-all',
    );
    return response.data;
  },

  // Users
  listUsers: async (params?: { page?: number; size?: number; role?: string; active_only?: boolean; with_brand?: boolean; search?: string }): Promise<AdminUserListResponse> => {
    const response = await api.get<AdminUserListResponse>('/admin/users', { params });
    return response.data;
  },
  
  activateUser: async (userId: number): Promise<User> => {
    const response = await api.post<User>(`/admin/users/${userId}/activate`);
    return response.data;
  },
  
  previewUserDeletion: async (userId: number): Promise<AccountDeletionStats> => {
    const response = await api.get<AccountDeletionStats>(`/admin/users/${userId}/deletion-preview`);
    return response.data;
  },

  deleteUserAccount: async (
    userId: number,
    deleteReviews: boolean,
    confirmation: AdminReauthConfirmation,
  ): Promise<{ deleted: boolean }> => {
    const response = await api.delete<{ deleted: boolean }>(`/admin/users/${userId}`, {
      data: { delete_reviews: deleteReviews, confirmation },
    });
    return response.data;
  },

  deactivateUser: async (userId: number, confirmation: AdminReauthConfirmation): Promise<User> => {
    const response = await api.post<User>(`/admin/users/${userId}/deactivate`, { confirmation });
    return response.data;
  },
  
  promoteToAdmin: async (userId: number, confirmation: AdminReauthConfirmation): Promise<User> => {
    const response = await api.post<User>(`/admin/users/${userId}/promote-admin`, { confirmation });
    return response.data;
  },

  demoteToUser: async (userId: number, confirmation: AdminReauthConfirmation): Promise<User> => {
    const response = await api.post<User>(`/admin/users/${userId}/demote-to-user`, { confirmation });
    return response.data;
  },

  linkUserToBrand: async (userId: number, brandId: number): Promise<User> => {
    const response = await api.post<User>(`/admin/users/${userId}/link-brand?brand_id=${brandId}`, {});
    return response.data;
  },

  unlinkUserFromBrand: async (userId: number): Promise<User> => {
    const response = await api.post<User>(`/admin/users/${userId}/unlink-brand`);
    return response.data;
  },

  getUserAchievements: async (userId: number): Promise<AdminAchievementOverview> => {
    const response = await api.get<AdminAchievementOverview>(`/admin/users/${userId}/achievements`);
    return response.data;
  },

  grantUserAchievement: async (
    userId: number,
    code: string,
    reason: string,
  ): Promise<AdminAchievementOverview> => {
    const response = await api.post<AdminAchievementOverview>(
      `/admin/users/${userId}/achievements`,
      { code, reason },
    );
    return response.data;
  },

  revokeUserAchievement: async (
    userId: number,
    code: string,
    reason: string,
  ): Promise<AdminAchievementOverview> => {
    const response = await api.post<AdminAchievementOverview>(
      `/admin/users/${userId}/achievements/${code}/revoke`,
      { reason },
    );
    return response.data;
  },

  // Calculator Pro / subscriptions
  setUserProAccess: async (userId: number, grant: boolean): Promise<User> => {
    const response = await api.patch<User>(`/admin/users/${userId}/pro-access`, { grant });
    return response.data;
  },

  getCalculatorSettings: async (): Promise<AdminCalculatorSettings> => {
    const response = await api.get<AdminCalculatorSettings>('/admin/calculator-settings');
    return response.data;
  },


  updateCalculatorProfileDefaults: async (
    profileDefaults: import('../types/api').CalculatorProfileDefaults,
  ): Promise<import('../types/api').CalculatorProfileDefaults> => {
    const response = await api.put<import('../types/api').CalculatorProfileDefaults>(
      '/admin/calculator-profile-defaults',
      profileDefaults,
    );
    return response.data;
  },

  getCalculatorCountryDefaults: async (
  ): Promise<import('../types/api').CalculatorCountryDefaultsMap> => {
    const response = await api.get<import('../types/api').CalculatorCountryDefaultsMap>(
      '/admin/calculator-country-defaults',
    );
    return response.data;
  },

  updateCalculatorCountryDefaults: async (
    countryDefaults: import('../types/api').CalculatorCountryDefaultsMap,
  ): Promise<import('../types/api').CalculatorCountryDefaultsMap> => {
    const response = await api.put<import('../types/api').CalculatorCountryDefaultsMap>(
      '/admin/calculator-country-defaults',
      countryDefaults,
    );
    return response.data;
  },

  // Notifications
  sendNotification: async (data: {
    user_ids: number[];
    title: string;
    message: string;
    link?: string | null;
  }): Promise<{ success: boolean; message: string; count: number; sent_to: number[] }> => {
    const response = await api.post('/admin/notifications/send', data);
    return response.data;
  },

  // Stats
  getStats: async (refresh?: boolean): Promise<{
    users: {
      total: number; brands: number; admins: number;
      registered_24h: number; registered_7d: number; registered_30d: number;
      active_24h: number; active_7d: number;
    };
    brands: { total: number; verified: number; pending_verification: number };
    presets: { total: number; pending_moderation: number; approved: number; rejected: number };
    content: {
      filaments: number; printers: number; printer_profiles: number;
      reviews_total: number; reviews_7d: number; wiki_articles: number;
    };
    hardware: {
      devices: number; live_printers: number; workshop_users: number;
      workshop_printer_threshold: number; workshop_launch_target: number;
      workshop_interest?: {
        total: number;
        over_threshold: number;
        threshold: number;
        recent_30d: number;
        countries: Array<{ country: string; count: number }>;
      };
      spools: number;
      gate_slots: number; gate_slots_assigned: number;
      sync_devices: number; sync_devices_active_7d: number;
    };
    calculator: {
      available: boolean;
      estimates_24h?: number; estimates_7d?: number; estimates_30d?: number;
      users_24h?: number; users_7d?: number; users_30d?: number;
      methods_30d?: Record<string, number>;
      profiles: number; saved_total: number; saved_30d: number; saved_by_users: number;
      quotes: number; quotes_30d: number; regular_quote_users: number;
    };
    feed_systems: {
      total: number; active: number;
      by_kind: Record<string, number>; by_provider: Record<string, number>;
      slots: number; printers_with_system: number;
      devices_happy_hare: number; devices_reporting_feed: number;
      devices_seen_7d: number; devices_seen_30d: number;
    };
    notifications: { unread: number };
    operations: Record<string, { count: number; oldest_at: string | null }>;
    catalog_quality: {
      active_filaments: number; with_density: number;
      with_nozzle_range: number; with_bed_range: number;
      with_country_cell: number; with_public_preset: number;
      import_batches: number; last_import_at: string | null;
    };
    activation: {
      definition: 'first_spool'; activated_total: number;
      registered_30d: number; activated_registered_30d: number; rate_30d: number;
    };
    profile_countries: {
      basis: 'current_profile';
      all: Array<{ country: string; count: number }>;
      registered_30d: Array<{ country: string; count: number }>;
    };
  }> => {
    const response = await api.get('/admin/stats', refresh ? { params: { refresh: true } } : undefined);
    return response.data;
  },

  getSetting: async (key: string): Promise<{ key: string; value: string | null }> => {
    const response = await api.get(`/admin/settings/${key}`);
    return response.data;
  },

  setSetting: async (key: string, value: string): Promise<{ key: string; value: string }> => {
    const response = await api.put(`/admin/settings/${key}`, { value });
    return response.data;
  },

  getDockerStats: async (): Promise<{
    containers: Array<{
      name: string; cpu: string; mem_usage: string; mem_perc: string;
      net_io: string; block_io: string; pids: string;
      restart_count: number; status: string;
    }>;
    error?: string;
  }> => {
    const response = await api.get('/admin/docker-stats');
    return response.data;
  },

  // Database Management
  getMigrationHistory: async (): Promise<{
    current_revision: string | null;
    heads: string[];
    migrations: Array<{
      revision: string;
      down_revision: string | null;
      branch_labels: string | null;
      is_head: boolean;
      is_applied: boolean;
      applied_at: string | null;
      description: string | null;
    }>;
  }> => {
    const response = await api.get('/admin/database/migrations');
    return response.data;
  },

  checkDatabaseIntegrity: async (): Promise<{
    is_valid: boolean;
    missing_tables: string[];
    message: string;
  }> => {
    const response = await api.get('/admin/database/integrity');
    return response.data;
  },

  getDatabaseStats: async (): Promise<{
    database_name: string;
    database_size: string;
    database_size_bytes: number;
    table_stats: Array<{
      schema: string;
      table: string;
      size: string;
      size_bytes: number;
      column_count: number;
      row_count: number;
    }>;
  }> => {
    const response = await api.get('/admin/database/stats');
    return response.data;
  },

  // Wiki Sync & Export
  syncWiki: async (): Promise<{
    success: boolean;
    message: string;
    created: number;
    updated: number;
    skipped: number;
    errors: number;
    details: Array<{
      file: string;
      status: string;
      title?: string;
      slug?: string;
      category?: string;
      reason?: string;
    }>;
  }> => {
    const response = await api.post('/admin/wiki/sync');
    return response.data;
  },

  exportWiki: async (): Promise<{
    success: boolean;
    message: string;
    exported: number;
    errors: number;
    details: Array<{
      file: string;
      status: string;
      title?: string;
      reason?: string;
    }>;
  }> => {
    const response = await api.post('/admin/wiki/export');
    return response.data;
  },

  exportArticle: async (id: number): Promise<void> => {
    const response = await api.get(`/admin/wiki/export/${id}`, {
      responseType: 'blob',
    });
    const contentDisposition = response.headers['content-disposition'];
    const filename = contentDisposition
      ? contentDisposition.split('filename=')[1]?.replace(/"/g, '')
      : `article-${id}.md`;
    downloadBlob(response.data, filename);
  },
};

// Notifications API
export const notificationsAPI = {
  // Получить список уведомлений
  list: async (params?: { page?: number; size?: number; unread_only?: boolean }, signal?: AbortSignal): Promise<NotificationListResponse> => {
    const response = await api.get('/notifications/', { params, signal });
    return response.data;
  },

  listFeed: async (params?: { limit?: number; cursor?: number; unread_only?: boolean }, signal?: AbortSignal): Promise<NotificationFeedResponse> => {
    const response = await api.get('/notifications/feed', { params, signal });
    return response.data;
  },

  get: async (notificationId: number, signal?: AbortSignal): Promise<Notification> => {
    const response = await api.get(`/notifications/${notificationId}`, { signal });
    return response.data;
  },

  // Получить количество непрочитанных уведомлений
  getUnreadCount: async (): Promise<{ unread_count: number }> => {
    const response = await api.get('/notifications/unread-count');
    return response.data;
  },

  // Отметить уведомление как прочитанное
  markAsRead: async (notificationId: number): Promise<Notification> => {
    const response = await api.patch(`/notifications/${notificationId}/read`);
    return response.data;
  },

  // Отметить все уведомления как прочитанные
  markAllAsRead: async (): Promise<{ marked_count: number; skipped_pending_count: number }> => {
    const response = await api.post('/notifications/mark-all-read');
    return response.data;
  },

  // Удалить уведомление
  delete: async (notificationId: number): Promise<{ message: string }> => {
    const response = await api.delete(`/notifications/${notificationId}`);
    return response.data;
  },

  deleteAll: async (readOnly?: boolean): Promise<{
    deleted_count: number;
    skipped_pending_count: number;
    message: string;
  }> => {
    const response = await api.delete('/notifications/all', {
      params: readOnly ? { read_only: true } : undefined,
    });
    return response.data;
  },
};

// OrcaSlicer Deleted Presets API
export const orcaslicerDeletedPresetsAPI = {
  list: async (
    notificationId: number,
    params?: { limit?: number; cursor?: number },
    signal?: AbortSignal,
  ): Promise<DeletedPresetDecisionFeedResponse> => {
    const response = await api.get(`/notifications/${notificationId}/deleted-presets`, { params, signal });
    return response.data;
  },
  // Сообщить об удалённых пресетах
  reportDeletedPresets: async (data: {
    deleted_presets: Array<{
      preset_id: number;
      preset_name: string;
      bundle_preset_name?: string | null;
    }>;
  }): Promise<{
    message: string;
    notification_id?: number | null;
    preset_count?: number | null;
    created_count?: number | null;
    saved_count?: number | null;
    rule?: string | null;
  }> => {
    const response = await api.post('/orcaslicer/deleted-presets', data);
    return response.data;
  },

  // Обработать действие пользователя для удалённого пресета
  handleAction: async (
    notificationId: number,
    data: {
      action: 'restore' | 'delete' | 'skip';
      preset_ids?: number[] | null;
      apply_to_all?: boolean;
      save_rule?: boolean;
    }
  ): Promise<{
    message: string;
    action: string;
    processed_count: number;
    total_count: number;
  }> => {
    const response = await api.post(`/orcaslicer/deleted-presets/${notificationId}/action`, data);
    return response.data;
  },

  // Автоматически обработать удалённые уведомления
  autoProcess: async (): Promise<{
    message: string;
    processed_count: number;
    notifications_processed: number;
  }> => {
    const response = await api.post('/orcaslicer/deleted-presets/auto-process');
    return response.data;
  },
};

// Feedback API
export async function getProtectedImageBlob(url: string, signal?: AbortSignal): Promise<Blob> {
  const endpoint = url.startsWith(API_BASE_URL) ? url.slice(API_BASE_URL.length) : url;
  const response = await api.get<Blob>(endpoint, { responseType: 'blob', signal });
  return response.data;
}

export const feedbackAPI = {
  // Создать обратную связь (требуется авторизация)
  create: async (data: {
    type: FeedbackType;
    subject: string;
    message: string;
    email?: string | null;
    // Source context
    source?: string | null;
    source_url?: string | null;
    source_id?: number | null;
    plugin_log?: string | null;
  }): Promise<Feedback> => {
    const response = await api.post<Feedback>('/feedback/', data);
    return response.data;
  },

  createWithImages: async (data: {
    payload: {
      type: FeedbackType;
      subject: string;
      message: string;
      email?: string | null;
      source?: string | null;
      source_url?: string | null;
      source_id?: number | null;
      plugin_log?: string | null;
    };
    images: File[];
  }): Promise<FeedbackDetail> => {
    const form = new FormData();
    form.append('payload', JSON.stringify(data.payload));
    data.images.forEach((image) => form.append('images', image, image.name));
    const response = await api.post<FeedbackDetail>('/feedback/with-images', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
    return response.data;
  },

  // Получить список своей обратной связи
  listMy: async (params?: { page?: number; size?: number }): Promise<FeedbackListResponse> => {
    const response = await api.get<FeedbackListResponse>('/feedback/my/list', { params });
    return response.data;
  },

  get: async (feedbackId: number): Promise<FeedbackDetail> => {
    const response = await api.get<FeedbackDetail>(`/feedback/${feedbackId}`);
    return response.data;
  },

  reply: async (
    feedbackId: number,
    data: { message: string; idempotency_key: string; plugin_log?: string },
  ): Promise<FeedbackDetail> => {
    const response = await api.post<FeedbackDetail>(`/feedback/${feedbackId}/messages`, data);
    return response.data;
  },

  replyWithImages: async (
    feedbackId: number,
    data: { message: string; idempotency_key: string; images: File[]; plugin_log?: string },
  ): Promise<FeedbackDetail> => {
    const form = new FormData();
    form.append('message', data.message);
    form.append('idempotency_key', data.idempotency_key);
    if (data.plugin_log) form.append('plugin_log', data.plugin_log);
    data.images.forEach((image) => form.append('images', image, image.name));
    const response = await api.post<FeedbackDetail>(
      `/feedback/${feedbackId}/messages-with-images`,
      form,
      { headers: { 'Content-Type': 'multipart/form-data' } },
    );
    return response.data;
  },

  getAttachmentBlob: getProtectedImageBlob,
};

export const adminCatalogCurationAPI = {
  list: async (offset = 0, size = 20): Promise<CatalogCurationList> =>
    (await api.get<CatalogCurationList>('/admin/catalog/curation/proposals', { params: { offset, size } })).data,
  get: async (id: number): Promise<CatalogCurationProposal> =>
    (await api.get<CatalogCurationProposal>(`/admin/catalog/curation/proposals/${id}`)).data,
  create: async (value: CatalogCurationInput): Promise<CatalogCurationProposal> =>
    (await api.post<CatalogCurationProposal>('/admin/catalog/curation/proposals', value)).data,
  update: async (id: number, revision: number, value: CatalogCurationInput): Promise<CatalogCurationProposal> =>
    (await api.patch<CatalogCurationProposal>(`/admin/catalog/curation/proposals/${id}`, { revision, ...value })).data,
  preview: async (id: number, revision: number): Promise<CatalogCurationPreview> =>
    (await api.post<CatalogCurationPreview>(`/admin/catalog/curation/proposals/${id}/preview`, { revision })).data,
  quoteChecks: async (id: number): Promise<CatalogQuoteCheckReport> =>
    (await api.get<CatalogQuoteCheckReport>(`/admin/catalog/curation/proposals/${id}/quote-checks`)).data,
  verifySources: async (id: number): Promise<CatalogQuoteCheckReport> =>
    (await api.post<CatalogQuoteCheckReport>(`/admin/catalog/curation/proposals/${id}/verify-sources`)).data,
  confirmImageClaim: async (
    id: number,
    claim: { scope: 'evidence'; sheet: string; key: string; field: string; confirmed: boolean },
  ): Promise<CatalogQuoteCheckReport> =>
    (await api.post<CatalogQuoteCheckReport>(`/admin/catalog/curation/proposals/${id}/quote-checks/image-confirmation`, claim)).data,
  apply: async (id: number, revision: number, confirmationToken: string): Promise<CatalogImportApplyResponse> =>
    (await api.post<CatalogImportApplyResponse>(`/admin/catalog/curation/proposals/${id}/apply`, {
      revision, confirmation_token: confirmationToken,
    })).data,
};

export const adminFilamentCorrectionsAPI = {
  list: async (status: FilamentCorrectionStatus, offset = 0, size = 20): Promise<FilamentCorrectionList> =>
    (await api.get<FilamentCorrectionList>('/admin/filament-corrections', { params: { status, offset, size } })).data,
  get: async (id: number): Promise<FilamentCorrectionRequest> =>
    (await api.get<FilamentCorrectionRequest>(`/admin/filament-corrections/${id}`)).data,
  resolve: async (id: number, value: FilamentCorrectionResolution): Promise<FilamentCorrectionRequest> =>
    (await api.post<FilamentCorrectionRequest>(`/admin/filament-corrections/${id}/resolve`, value)).data,
};

const AGENT_KEYS = '/admin/agent/service-accounts';

export const adminAgentServiceAccountAPI = {
  list: async (offset = 0, size = 20): Promise<AgentServiceAccountList> =>
    (await api.get<AgentServiceAccountList>(AGENT_KEYS, { params: { offset, size } })).data,
  create: async (name: string, scopes: string[], expiresAt?: string): Promise<AgentServiceAccountCreated> =>
    (await api.post<AgentServiceAccountCreated>(AGENT_KEYS, {
      name, scopes, ...(expiresAt ? { expires_at: expiresAt } : {}),
    })).data,
  updateScopes: async (id: number, scopes: string[]): Promise<AgentServiceAccount> =>
    (await api.patch<AgentServiceAccount>(`${AGENT_KEYS}/${id}`, { scopes })).data,
  revoke: async (id: number): Promise<AgentServiceAccount> =>
    (await api.post<AgentServiceAccount>(`${AGENT_KEYS}/${id}/revoke`)).data,
  accessLog: async (params: { accountId?: number; offset?: number; size?: number } = {}): Promise<AgentAccessLogList> =>
    (await api.get<AgentAccessLogList>(`${AGENT_KEYS}/access-log`, {
      params: { account_id: params.accountId, offset: params.offset ?? 0, size: params.size ?? 50 },
    })).data,
};

const AGENT_CONNECT = '/admin/agent/connect-requests';

export const adminAgentConnectAPI = {
  /** Open requests only; decided and expired ones are not listed. */
  list: async (): Promise<AgentConnectRequestList> =>
    (await api.get<AgentConnectRequestList>(AGENT_CONNECT)).data,
  /** The server counts the term from its own clock. */
  approve: async (id: number, scopes: string[], days: number): Promise<AgentServiceAccount> =>
    (await api.post<AgentServiceAccount>(`${AGENT_CONNECT}/${id}/approve`, { scopes, days })).data,
  reject: async (id: number): Promise<void> => {
    await api.post(`${AGENT_CONNECT}/${id}/reject`);
  },
};

const AGENT_PROPOSALS = '/admin/agent/proposals';

export const adminAgentProposalAPI = {
  /** Without a status the server lists pending proposals only. */
  list: async (params: { kind?: AgentProposalKind; status?: AgentProposalStatus | 'all'; offset?: number; size?: number } = {}): Promise<AgentProposalList> =>
    (await api.get<AgentProposalList>(AGENT_PROPOSALS, {
      params: {
        kind: params.kind,
        status: params.status,
        offset: params.offset ?? 0,
        size: params.size ?? 20,
      },
    })).data,
  accept: async (id: number, note?: string): Promise<AgentProposal> =>
    (await api.post<AgentProposal>(`${AGENT_PROPOSALS}/${id}/accept`, { note: note || null })).data,
  /** Accepts each one on its own; the ones that fail are listed with their error code. */
  acceptMany: async (ids: number[]): Promise<AgentProposalBatchResult> =>
    (await api.post<AgentProposalBatchResult>(`${AGENT_PROPOSALS}/accept`, { ids })).data,
  reject: async (id: number, note: string): Promise<AgentProposal> =>
    (await api.post<AgentProposal>(`${AGENT_PROPOSALS}/${id}/reject`, { note })).data,
};

export const adminCatalogImportAPI = {
  downloadTemplate: async (): Promise<Blob> => {
    const response = await api.get('/admin/catalog/master-import/template', {
      responseType: 'blob',
    });
    return response.data;
  },

  previewWorkbook: async (file: File): Promise<CatalogImportPreview> => {
    const form = new FormData();
    form.append('file', file);
    const response = await api.post<CatalogImportPreview>(
      '/admin/catalog/master-import/preview',
      form,
      { headers: { 'Content-Type': 'multipart/form-data' } },
    );
    return response.data;
  },

  previewDraft: async (draft: CatalogImportDraft): Promise<CatalogImportPreview> => {
    const response = await api.post<CatalogImportPreview>(
      '/admin/catalog/master-import/preview-draft',
      draft,
    );
    return response.data;
  },

  apply: async (
    draft: CatalogImportDraft,
    confirmationToken: string,
  ): Promise<CatalogImportApplyResponse> => {
    const response = await api.post<CatalogImportApplyResponse>(
      '/admin/catalog/master-import/apply',
      { draft, confirmation_token: confirmationToken },
    );
    return response.data;
  },

  history: async (): Promise<CatalogImportHistory> => {
    const response = await api.get<CatalogImportHistory>('/admin/catalog/master-import/history');
    return response.data;
  },
};

// Admin Feedback API (только для админов)
export const adminFeedbackAPI = {
  // Получить список всей обратной связи
  list: async (params?: {
    page?: number;
    size?: number;
    status?: string;
    type?: FeedbackType;
    source?: string;
    search?: string;
    awaiting_reply?: boolean;
    sort?: 'updated' | 'attention';
  }, signal?: AbortSignal): Promise<FeedbackListResponse> => {
    const response = await api.get<FeedbackListResponse>('/feedback/', { params, signal });
    return response.data;
  },

  // Получить обратную связь по ID
  get: async (feedbackId: number): Promise<FeedbackDetail> => {
    const response = await api.get<FeedbackDetail>(`/feedback/${feedbackId}`);
    return response.data;
  },

  markRead: async (feedbackId: number, throughMessageId: number): Promise<FeedbackDetail> => {
    const response = await api.post<FeedbackDetail>(`/feedback/${feedbackId}/read`, {
      through_message_id: throughMessageId,
    });
    return response.data;
  },

  // Обновить обратную связь (ответить, изменить статус)
  update: async (feedbackId: number, data: {
    status?: string;
    admin_response?: string | null;
    reply_idempotency_key?: string | null;
  }): Promise<FeedbackDetail> => {
    const response = await api.patch<FeedbackDetail>(`/feedback/${feedbackId}`, data);
    return response.data;
  },

  reply: async (feedbackId: number, data: {
    message: string;
    idempotency_key: string;
    images: File[];
    /** The agent draft this reply came from; sending accepts it. */
    agent_proposal_id?: number;
  }): Promise<FeedbackDetail> => {
    const form = new FormData();
    form.append('message', data.message);
    form.append('idempotency_key', data.idempotency_key);
    if (data.agent_proposal_id) form.append('agent_proposal_id', String(data.agent_proposal_id));
    data.images.forEach((image) => form.append('images', image));
    const response = await api.post<FeedbackDetail>(`/feedback/${feedbackId}/admin-reply`, form, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
    return response.data;
  },

  // Удалить обратную связь
  delete: async (feedbackId: number): Promise<{ success: boolean }> => {
    const response = await api.delete(`/feedback/${feedbackId}`);
    return response.data;
  },

  downloadPluginLog: async (feedbackId: number, messageId?: number): Promise<Blob> => {
    const path = messageId === undefined
      ? `/feedback/${feedbackId}/plugin-log`
      : `/feedback/${feedbackId}/messages/${messageId}/plugin-log`;
    const response = await api.get(path, {
      responseType: 'blob',
    });
    return response.data;
  },
};

// Admin Notifications API (только для админов)
export const adminNotificationsAPI = {
  preview: async (data: {
    audience: NotificationCampaignAudience;
    user_ids?: number[];
    title: string;
    message: string;
    link?: string | null;
    /** The agent draft this broadcast came from; confirming accepts it. */
    agent_proposal_id?: number;
  }): Promise<NotificationCampaignPreview> => {
    const response = await api.post<NotificationCampaignPreview>(
      '/admin/communications/broadcasts/preview',
      data,
    );
    return response.data;
  },

  confirm: async (confirmationToken: string): Promise<NotificationCampaignSendResult> => {
    const response = await api.post<NotificationCampaignSendResult>(
      '/admin/communications/broadcasts/confirm',
      { confirmation_token: confirmationToken },
    );
    return response.data;
  },

  cancel: async (campaignId: string): Promise<void> => {
    await api.delete(`/admin/communications/broadcasts/${campaignId}`);
  },

  history: async (params?: { page?: number; size?: number }): Promise<NotificationCampaignHistoryResponse> => {
    const response = await api.get<NotificationCampaignHistoryResponse>(
      '/admin/communications/broadcasts',
      { params },
    );
    return response.data;
  },
};

export const adminCommunicationsAPI = {
  listEmailThreads: async (params?: {
    page?: number;
    size?: number;
    status?: EmailThreadStatus;
  }): Promise<EmailThreadListResponse> => {
    const response = await api.get<EmailThreadListResponse>('/admin/communications/email-threads', { params });
    return response.data;
  },

  createEmailThread: async (data: {
    to: string;
    participant_name?: string;
    subject: string;
    body: string;
    html_body?: string;
    sender_profile: EmailSenderProfile;
    language: EmailLanguage;
    idempotency_key: string;
    attachments?: File[];
  }): Promise<EmailThreadDetail> => {
    const form = new FormData();
    form.append('to', data.to);
    if (data.participant_name) form.append('participant_name', data.participant_name);
    form.append('subject', data.subject);
    form.append('body', data.body);
    if (data.html_body) form.append('html_body', data.html_body);
    form.append('sender_profile', data.sender_profile);
    form.append('language', data.language);
    form.append('idempotency_key', data.idempotency_key);
    data.attachments?.forEach((file) => form.append('attachments', file, file.name));
    const response = await api.post<EmailThreadDetail>('/admin/communications/email-threads', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
    return response.data;
  },

  getEmailThread: async (threadId: number): Promise<EmailThreadDetail> => {
    const response = await api.get<EmailThreadDetail>(`/admin/communications/email-threads/${threadId}`);
    return response.data;
  },

  markEmailThreadRead: async (threadId: number, throughMessageId: number): Promise<EmailThreadDetail> => {
    const response = await api.post<EmailThreadDetail>(
      `/admin/communications/email-threads/${threadId}/read`,
      { through_message_id: throughMessageId },
    );
    return response.data;
  },

  updateEmailThread: async (threadId: number, status: EmailThreadStatus): Promise<EmailThreadDetail> => {
    const response = await api.patch<EmailThreadDetail>(`/admin/communications/email-threads/${threadId}`, { status });
    return response.data;
  },

  deleteEmailThread: async (threadId: number): Promise<void> => {
    await api.delete(`/admin/communications/email-threads/${threadId}`);
  },

  replyToEmailThread: async (threadId: number, data: {
    body: string;
    html_body?: string;
    sender_profile?: EmailSenderProfile;
    idempotency_key: string;
    attachments?: File[];
  }): Promise<EmailMessage> => {
    const form = new FormData();
    form.append('body', data.body);
    if (data.html_body) form.append('html_body', data.html_body);
    if (data.sender_profile) form.append('sender_profile', data.sender_profile);
    form.append('idempotency_key', data.idempotency_key);
    data.attachments?.forEach((file) => form.append('attachments', file, file.name));
    const response = await api.post<EmailMessage>(
      `/admin/communications/email-threads/${threadId}/reply`,
      form,
      { headers: { 'Content-Type': 'multipart/form-data' } },
    );
    return response.data;
  },

  downloadEmailAttachment: async (
    threadId: number,
    messageId: number,
    attachmentIndex: number,
    preview = false,
  ): Promise<Blob> => {
    const response = await api.get(
      `/admin/communications/email-threads/${threadId}/messages/${messageId}/attachments/${attachmentIndex}`,
      { responseType: 'blob', params: preview ? { preview: true } : undefined },
    );
    return response.data;
  },
};

// Downloads API
export const downloadsAPI = {
  getPluginDownloads: async (signal?: AbortSignal): Promise<PluginDownloadsResponse> => {
    const response = await api.get('/downloads/plugins', { signal });
    return response.data;
  },
};

// Wiki API
export const wikiAPI = {
  getGuideProgress: async (): Promise<WikiGuideProgressResponse> => {
    const response = await api.get<WikiGuideProgressResponse>('/wiki/progress');
    return response.data;
  },

  mergeGuideProgress: async (guideIds: string[]): Promise<WikiGuideProgressResponse> => {
    const response = await api.put<WikiGuideProgressResponse>('/wiki/progress', {
      guide_ids: guideIds,
    });
    return response.data;
  },

  // Categories
  listCategories: async (params?: { page?: number; page_size?: number; space?: WikiSpaceKey; language?: WikiLanguage }): Promise<WikiCategoryListResponse> => {
    const response = await api.get('/wiki/categories', { params });
    return response.data;
  },
  
  getCategory: async (slug: string): Promise<WikiCategory> => {
    const response = await api.get(`/wiki/categories/${slug}`);
    return response.data;
  },
  
  // Articles
  listArticles: async (params?: {
    page?: number;
    page_size?: number;
    category_slug?: string;
    search?: string;
    published_only?: boolean;
    space?: WikiSpaceKey;
    language?: WikiLanguage;
  }): Promise<WikiArticleListResponse> => {
    const response = await api.get('/wiki/articles', { params });
    return response.data;
  },
  
  getArticle: async (slug: string): Promise<WikiArticle> => {
    const response = await api.get(`/wiki/articles/${slug}`);
    return response.data;
  },

  getArticleTranslation: async (slug: string, language: WikiLanguage): Promise<WikiArticleTranslation> => {
    const response = await api.get(`/wiki/articles/${slug}/translation/${language}`);
    return response.data;
  },

  recordArticleView: async (slug: string): Promise<void> => {
    await api.post(`/wiki/articles/${slug}/view`);
  },
  
  searchArticles: async (q: string, params?: { page?: number; page_size?: number; space?: WikiSpaceKey; language?: WikiLanguage }): Promise<WikiArticleListResponse> => {
    const response = await api.get('/wiki/search', { params: { q, ...params } });
    return response.data;
  },

  // Feedback
  getFeedbackStats: async (articleSlug: string): Promise<WikiFeedbackStats> => {
    const response = await api.get(`/wiki/articles/${articleSlug}/feedback/stats`);
    return response.data;
  },

  createFeedback: async (articleSlug: string, data: WikiFeedbackCreate): Promise<WikiFeedback> => {
    const response = await api.post(`/wiki/articles/${articleSlug}/feedback`, data);
    return response.data;
  },

  removeHelpfulMark: async (articleSlug: string): Promise<void> => {
    await api.delete(`/wiki/articles/${articleSlug}/feedback/helpful`);
  },

  listFeedback: async (articleSlug: string, params?: { page?: number; page_size?: number }): Promise<WikiFeedback[]> => {
    const response = await api.get(`/wiki/articles/${articleSlug}/feedback`, { params });
    return response.data;
  },

  listSpaces: async (): Promise<WikiSpace[]> => {
    const response = await api.get('/wiki/spaces');
    return response.data;
  },

  uploadMedia: async (file: File): Promise<{
    id: string;
    url: string;
    mime_type: 'image/webp';
    width: number;
    height: number;
    size_bytes: number;
  }> => {
    const formData = new FormData();
    formData.append('file', file);
    const response = await api.post('/wiki/author/media', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
    return response.data;
  },

  listStagedMedia: async (): Promise<WikiMediaAsset[]> => {
    const response = await api.get('/wiki/author/media');
    return response.data;
  },

  deleteStagedMedia: async (publicId: string): Promise<void> => {
    await api.delete(`/wiki/author/media/${publicId}`);
  },

  getMediaBlob: getProtectedImageBlob,

  createAuthoredArticle: async (data: {
    category_id: number;
    space_key?: WikiSpaceKey;
    language?: WikiLanguage;
    title: string;
    slug?: string | null;
    content_key?: string | null;
    summary: string;
    content: string;
    tags?: string[] | null;
    edit_summary?: string | null;
    publish?: boolean;
  }): Promise<WikiRevision> => {
    const response = await api.post('/wiki/author/articles', data);
    return response.data;
  },

  createRevision: async (articleId: number, data: {
    title?: string;
    summary?: string;
    content?: string;
    tags?: string[] | null;
    edit_summary?: string | null;
  }): Promise<WikiRevision> => {
    const response = await api.post(`/wiki/author/articles/${articleId}/revisions`, data);
    return response.data;
  },

  updateRevision: async (revisionId: number, data: {
    title?: string;
    summary?: string;
    content?: string;
    tags?: string[] | null;
    edit_summary?: string | null;
  }): Promise<WikiRevision> => {
    const response = await api.patch(`/wiki/author/revisions/${revisionId}`, data);
    return response.data;
  },

  submitRevision: async (revisionId: number, editSummary?: string | null): Promise<WikiRevision> => {
    const response = await api.post(`/wiki/author/revisions/${revisionId}/submit`, {
      edit_summary: editSummary ?? null,
    });
    return response.data;
  },

  withdrawRevision: async (revisionId: number): Promise<WikiRevision> => {
    const response = await api.post(`/wiki/author/revisions/${revisionId}/withdraw`);
    return response.data;
  },

  retryRevision: async (revisionId: number): Promise<WikiRevision> => {
    const response = await api.post(`/wiki/author/revisions/${revisionId}/retry`);
    return response.data;
  },

  listReviewableRevisions: async (params?: { page?: number; page_size?: number }): Promise<WikiRevisionListResponse> => {
    const response = await api.get('/wiki/revisions/reviewable', { params });
    return response.data;
  },

  reviewRevision: async (revisionId: number, data: {
    verdict: WikiReviewVerdict;
    comment?: string | null;
    evidence_url?: string | null;
  }): Promise<WikiRevision> => {
    const response = await api.post(`/wiki/revisions/${revisionId}/reviews`, data);
    return response.data;
  },

  listOwnRevisions: async (params?: {
    status?: WikiRevisionStatus;
    page?: number;
    page_size?: number;
  }): Promise<WikiRevisionListResponse> => {
    const response = await api.get('/wiki/author/revisions', { params });
    return response.data;
  },

  listModerationRevisions: async (params?: {
    status?: WikiRevisionStatus;
    page?: number;
    page_size?: number;
  }): Promise<WikiRevisionListResponse> => {
    const response = await api.get('/wiki/moderation/revisions', { params });
    return response.data;
  },

  decideRevision: async (
    revisionId: number,
    data: { decision: 'publish' | 'reject'; review_note?: string | null },
  ): Promise<WikiRevision> => {
    const response = await api.post(`/wiki/moderation/revisions/${revisionId}/decision`, data);
    return response.data;
  },

  listRevisionHistory: async (
    articleSlug: string,
    params?: { page?: number; page_size?: number },
  ): Promise<WikiPublicRevisionListResponse> => {
    const response = await api.get(`/wiki/articles/${articleSlug}/history`, { params });
    return response.data;
  },

  // Admin CRUD
  createArticle: async (data: {
    category_id: number;
    title: string;
    slug: string;
    content_key?: string | null;
    summary: string;
    content: string;
    tags?: string[] | null;
    author?: string | null;
    published?: boolean;
    order?: number;
  }): Promise<WikiArticle> => {
    const response = await api.post<WikiArticle>('/wiki/articles', data);
    return response.data;
  },

  updateArticle: async (id: number, data: {
    category_id?: number;
    title?: string;
    slug?: string;
    summary?: string;
    content?: string;
    tags?: string[] | null;
    author?: string | null;
    published?: boolean;
    order?: number;
  }): Promise<WikiArticle> => {
    const response = await api.patch<WikiArticle>(`/wiki/articles/${id}`, data);
    return response.data;
  },

  deleteArticle: async (id: number): Promise<void> => {
    await api.delete(`/wiki/articles/${id}`);
  },

  createCategory: async (data: {
    name: string;
    slug: string;
    description: string;
    icon?: string | null;
    order?: number;
  }): Promise<WikiCategory> => {
    const response = await api.post<WikiCategory>('/wiki/categories', data);
    return response.data;
  },

  updateCategory: async (id: number, data: {
    name?: string;
    slug?: string;
    description?: string;
    icon?: string | null;
    order?: number;
  }): Promise<WikiCategory> => {
    const response = await api.patch<WikiCategory>(`/wiki/categories/${id}`, data);
    return response.data;
  },

  deleteCategory: async (id: number): Promise<void> => {
    await api.delete(`/wiki/categories/${id}`);
  },
};

// ── Spools API ───────────────────────────────────────────────────────────────

export type SpoolState = 'active' | 'shelf' | 'archived' | 'empty';

export interface SpoolFilamentInfo {
  id: number;
  name: string;
  material_type: string;
  color_name: string | null;
  color_hex: string | null;
  brand_name: string | null;
  price_per_kg: number | null;
  currency: string | null; // валюта бренда (для price_per_kg)
  required_nozzle_hrc: number | null;
  qr_code?: string | null;
  visual_settings?: FilamentVisualSettings | null;
}

export interface UserSpool {
  id: number;
  user_id: number;
  filament_id: number | null;
  preferred_preset_id?: number | null;
  filament: SpoolFilamentInfo | null;
  compat_import_id?: number | null;
  initial_weight_g: number;
  used_weight_g: number;
  remaining_weight_g: number;
  remaining_pct: number;
  price: number | null;
  currency: string | null;
  state: SpoolState;
  source: string;
  lot_nr: string | null;
  comment: string | null;
  created_at: string;
  updated_at: string;
  last_used_at: string | null;
  extra: Record<string, string> | null;
  collection_ids?: number[];
  /** Another workshop member's spool: whose it is. Absent on the person's own. */
  owner_name?: string | null;
}

export interface SpoolCompatImportMaterial {
  name: string | null;
  brand_name: string | null;
  material_type: string | null;
  color_hex: string | null;
  diameter: number | null;
  density: number | null;
  weight: number | null;
  spool_weight: number | null;
  settings_extruder_temp: number | null;
  settings_bed_temp: number | null;
}

export interface SpoolCompatImportDetail {
  id: number;
  revision: number;
  source: string;
  material: SpoolCompatImportMaterial;
  spools: Array<{ id: number; name: string }>;
  resolved_filament_id: number | null;
}

export interface SpoolCompatImportPreview extends SpoolCompatImportDetail {
  preview_token: string;
  target_filament: {
    id: number;
    name: string;
    brand_name: string | null;
    material_type: string;
    color_hex: string | null;
    diameter: number | null;
    density: number | null;
  };
  differences: Array<{
    field: string;
    imported: string | number | null;
    catalog: string | number | null;
  }>;
}

export interface SpoolCompatImportResolveResult {
  id: number;
  revision: number;
  filament_id: number;
  spool_ids: number[];
}

export type SpoolStateGroup = 'available' | 'archived';

export interface SpoolFeedParams {
  limit?: number;
  cursor?: string;
  state?: SpoolState;
  state_group?: SpoolStateGroup;
  filament_id?: number;
  group_key?: string;
  collection_id?: number;
  no_collection?: boolean;
}

export interface SpoolGroupsParams {
  limit?: number;
  cursor?: string;
  state?: SpoolState;
  state_group?: SpoolStateGroup;
  collection_id?: number;
  no_collection?: boolean;
  group_by?: 'product' | 'brand' | 'type';
}

export interface SpoolGroup {
  key: string;
  spool_count: number;
  state_counts: Record<SpoolState, number>;
  available_remaining_weight_g: number;
  unknown_mass_count: number;
  latest_spool: UserSpool;
}

export interface SpoolGroupsResponse {
  items: SpoolGroup[];
  next_cursor: string | null;
  summary: {
    total: number;
    group_count: number;
    available_remaining_weight_g: number;
    unknown_mass_count: number;
  };
}

export interface SpoolCollection {
  id: number;
  name: string;
  spool_count: number;
}

export interface SpoolFeedSummary {
  total: number;
  state_counts: Record<SpoolState, number>;
  available_remaining_weight_g: number | null;
}

export interface SpoolFeedResponse {
  items: UserSpool[];
  next_cursor: string | null;
  summary: SpoolFeedSummary;
}

export interface UserSpoolQrIdentity {
  spool_id: number;
  filament_id: number;
  issuer: 'user' | 'manufacturer';
  state: 'active' | 'pending_retirement' | 'linked';
  revision: number;
  short_code: string;
  target_url: string;
  retirement_started_at: string | null;
  purge_after: string | null;
}

export type SpoolTagTechnology = 'unknown' | 'nfc' | 'uhf_rfid';

export interface SpoolTag {
  id: number;
  spool_id: number;
  uid: string;
  technology: SpoolTagTechnology;
  format: string | null;
  created_at: string;
  updated_at: string;
}

export interface SpoolTagCreatePayload {
  uid: string;
  technology: SpoolTagTechnology;
  format?: string | null;
}

/** Filament facts a factory or open-format tag states; every field is optional. */
export interface DecodedSpoolTag {
  material?: string;
  name?: string;
  vendor_name?: string;
  color_hex?: string;
  diameter?: number;
  weight?: number;
  initial_weight?: number;
  used_weight?: number;
  extruder_temp?: number;
  bed_temp?: number;
}

export interface SpoolTagIdentity {
  uid: string;
  status: 'matched' | 'unlinked';
  spool_id: number | null;
  /** The format the tag's memory was read as (tigertag, openspool, openprinttag). */
  format?: string | null;
  decoded?: DecodedSpoolTag | null;
  /** The one catalog filament the tag's brand, material and colour name. */
  filament_id?: number | null;
}

export interface SpoolCreatePayload {
  filament_id?: number | null;
  initial_weight_g: number;
  used_weight_g?: number;
  price?: number | null;
  currency?: string | null;
  state?: SpoolState;
  source?: string;
  lot_nr?: string | null;
  comment?: string | null;
}

export interface SpoolSpendingCurrency {
  currency: string | null;
  bought_total: number;
  bought_count: number;
  bought_priced_count: number;
  consumed_value: number;
  consumed_grams_priced: number;
  shelf_value: number;
  shelf_grams: number;
}

export interface SpoolSpendingGroup {
  key: string | null;
  currency: string | null;
  bought_total: number;
  bought_count: number;
  initial_weight_g: number;
  price_per_kg: number | null;
  catalog_price_per_kg: number | null;
}

export interface SpoolSpending {
  months: number;
  currencies: SpoolSpendingCurrency[];
  unpriced: {
    spools_without_price: number;
    spools_total: number;
    consumed_grams_without_price: number;
    unreconciled_grams: number;
    shelf_grams_without_price: number;
  };
  by_month: Array<{
    month: string;
    currencies: Array<{ currency: string | null; bought_total: number; consumed_value: number }>;
  }>;
  by_brand: SpoolSpendingGroup[];
  by_material: SpoolSpendingGroup[];
}

export interface SpoolBatchCreatePayload extends Omit<SpoolCreatePayload, 'price'> {
  base_preset_id?: number | null;
  idempotency_key: string;
  quantity: number;
  price_mode: 'per_spool' | 'total';
  price: number | null;
}

export interface SpoolFromTagCreatePayload extends SpoolCreatePayload {
  base_preset_id?: number;
  tag: SpoolTagCreatePayload;
}

export interface SpoolBatchCreateResult {
  spools: UserSpool[];
  replayed: boolean;
}

export interface SpoolUpdatePayload {
  filament_id?: number | null;
  initial_weight_g?: number;
  used_weight_g?: number;
  expected_initial_weight_g?: number;
  expected_used_weight_g?: number;
  price?: number | null;
  currency?: string | null;
  state?: SpoolState;
  lot_nr?: string | null;
  comment?: string | null;
}

export interface SpoolManagerFilamentMatch {
  id: number;
  name: string;
  brand_name: string;
  material_type: string;
  color_name: string | null;
  color_hex: string | null;
}

/** Equal imported spools that the catalogue has a filament for now. */
/** Equal spools of one person, as they described them, beside a filament. */
export interface SpoolCatalogPair {
  spool_ids: number[];
  names: string[];
  vendor: string | null;
  material: string | null;
  color_name: string | null;
  color_hex: string | null;
  filament: SpoolManagerFilamentMatch;
}

export interface SpoolCatalogOffer extends SpoolCatalogPair {
  /** False when the catalogue says more than the spool does. */
  certain: boolean;
}

/** An import linked these spools to a filament that contradicts them. */
export interface SpoolCatalogQuestion extends SpoolCatalogPair {
  /** The filament that does fit, when the catalogue has it. */
  better: SpoolManagerFilamentMatch | null;
}

export interface SpoolCatalogOffers {
  items: SpoolCatalogOffer[];
  spool_count: number;
  questions: SpoolCatalogQuestion[];
}

export interface SpoolManagerPreviewRow {
  row_number: number;
  fingerprint: string;
  status: 'ready' | 'already_imported' | 'invalid';
  spool_name: string;
  vendor: string | null;
  material: string | null;
  color_name: string | null;
  color_hex: string | null;
  serial_number: string | null;
  initial_weight_g: number | null;
  used_weight_g: number | null;
  remaining_weight_g: number | null;
  empty_spool_weight_g: number | null;
  price: number | null;
  currency: string | null;
  suggested_filament: SpoolManagerFilamentMatch | null;
  warnings: string[];
}

export interface SpoolManagerPreviewResponse {
  file_name: string;
  file_sha256: string;
  total_rows: number;
  importable_rows: number;
  matched_rows: number;
  unmatched_rows: number;
  duplicate_rows: number;
  invalid_rows: number;
  rows: SpoolManagerPreviewRow[];
}

export interface SpoolManagerImportResponse {
  created: number;
  skipped_existing: number;
  skipped_unselected: number;
  invalid: number;
  created_spool_ids: number[];
  created_draft_ids: number[];
}

export type SpoolImportSemanticField =
  | 'spool_name'
  | 'vendor'
  | 'material'
  | 'color_name'
  | 'color_hex'
  | 'serial_number'
  | 'initial_weight'
  | 'used_weight'
  | 'remaining_weight'
  | 'empty_spool_weight'
  | 'price'
  | 'currency'
  | 'note'
  | 'density'
  | 'diameter'
  | 'diameter_tolerance'
  | 'flow_rate_compensation'
  | 'nozzle_temperature'
  | 'bed_temperature'
  | 'enclosure_temperature'
  | 'nozzle_temperature_offset'
  | 'bed_temperature_offset'
  | 'enclosure_temperature_offset'
  | 'total_length'
  | 'used_length'
  | 'first_use'
  | 'last_use'
  | 'purchased_from'
  | 'purchased_on';

export type SpoolImportUnit = 'g' | 'kg' | 'mm' | 'm';

export interface SpoolImportColumnMapping {
  fields: Partial<Record<SpoolImportSemanticField, string>>;
  units: Partial<Record<SpoolImportSemanticField, SpoolImportUnit>>;
}

export interface SpoolImportPreviewResponse extends SpoolManagerPreviewResponse {
  detected_format: 'octoprint_spoolmanager_csv' | 'custom_csv' | null;
  detected_label: string | null;
  mapping_required: boolean;
  available_columns: string[];
  sample_rows: Array<Record<string, string>>;
  suggested_mapping: SpoolImportColumnMapping | null;
  required_fields: SpoolImportSemanticField[];
}

export interface SpoolImportResponse extends SpoolManagerImportResponse {
  detected_format: 'octoprint_spoolmanager_csv' | 'custom_csv';
}

export const orcaSlicesAPI = {
  report: async (slices: OrcaSliceReportInput[]): Promise<OrcaSliceReportAccepted> => {
    const response = await api.post<OrcaSliceReportAccepted>('/orcaslicer/slices', { slices });
    return response.data;
  },

  list: async (limit = 20): Promise<OrcaSliceReport[]> => {
    const response = await api.get<OrcaSliceReport[]>('/orcaslicer/slices', { params: { limit } });
    return response.data;
  },

  remove: async (sliceId: number): Promise<void> => {
    await api.delete(`/orcaslicer/slices/${sliceId}`);
  },
};

export const printJobsAPI = {
  list: async (params?: {
    physical_printer_id?: number;
    page?: number;
    size?: number;
  }): Promise<import('../types/api').PrintJobListResponse> => {
    const response = await api.get<import('../types/api').PrintJobListResponse>(
      '/print-jobs',
      { params },
    );
    return response.data;
  },

  create: async (
    payload: import('../types/api').PrintJobCreate,
  ): Promise<import('../types/api').PrintJob> => {
    const response = await api.post<import('../types/api').PrintJob>('/print-jobs', payload);
    return response.data;
  },

  transition: async (
    jobId: number,
    payload: {
      idempotency_key: string;
      status: import('../types/api').PrintJobStatus;
      note?: string | null;
    },
  ): Promise<import('../types/api').PrintJob> => {
    const response = await api.post<import('../types/api').PrintJob>(
      `/print-jobs/${jobId}/events`,
      payload,
    );
    return response.data;
  },

  /** The spools an uncharged part of the print may have come from. */
  chargeOptions: async (
    jobId: number,
    issue: { reason: string; slot_index: number | null },
    signal?: AbortSignal,
  ): Promise<import('../types/api').PrintJobChargeOptions> => {
    const response = await api.get<import('../types/api').PrintJobChargeOptions>(
      `/print-jobs/${jobId}/charge-options`,
      { params: { reason: issue.reason, slot_index: issue.slot_index ?? undefined }, signal },
    );
    return response.data;
  },

  charge: async (
    jobId: number,
    payload: {
      idempotency_key: string;
      reason: string;
      slot_index: number | null;
      spool_id: number;
      weight_g: number;
    },
  ): Promise<{ job: import('../types/api').PrintJob; deducted_weight_g: number }> => {
    const response = await api.post<{
      job: import('../types/api').PrintJob;
      deducted_weight_g: number;
    }>(`/print-jobs/${jobId}/charges`, payload);
    return response.data;
  },
};

export type StockAlertScope = 'all' | 'spool' | 'material';

export interface StockAlertRule {
  id: number;
  scope: StockAlertScope;
  spool_id: number | null;
  material_key: string | null;
  threshold_g: number;
  enabled: boolean;
}

export interface StockAlertRules {
  default_threshold_g: number;
  rules: StockAlertRule[];
}

export interface StockAlertRulePayload {
  scope: StockAlertScope;
  spool_id?: number;
  material_key?: string;
  threshold_g: number;
  enabled: boolean;
}

export const stockAlertsAPI = {
  rules: async (signal?: AbortSignal): Promise<StockAlertRules> => {
    const response = await api.get<StockAlertRules>('/stock-alerts/rules', { signal });
    return response.data;
  },

  saveRule: async (payload: StockAlertRulePayload): Promise<StockAlertRule> => {
    const response = await api.put<StockAlertRule>('/stock-alerts/rules', payload);
    return response.data;
  },

  deleteRule: async (id: number): Promise<void> => {
    await api.delete(`/stock-alerts/rules/${id}`);
  },
};

export const spoolsAPI = {
  catalogOffers: async (signal?: AbortSignal): Promise<SpoolCatalogOffers> => {
    const response = await api.get<SpoolCatalogOffers>('/spools/catalog-offers', { signal });
    return response.data;
  },

  linkCatalogOffers: async (
    items: Array<{ filament_id: number; spool_ids: number[] }>,
  ): Promise<{ linked_spool_ids: number[] }> => {
    const response = await api.post<{ linked_spool_ids: number[] }>('/spools/catalog-links', { items });
    return response.data;
  },

  /** ``filament_id`` is the linked one to keep it, the better one, or null to unlink. */
  answerCatalogQuestion: async (answer: {
    spool_ids: number[]; linked_filament_id: number; filament_id: number | null;
  }): Promise<{ spool_ids: number[] }> => {
    const response = await api.post<{ spool_ids: number[] }>('/spools/catalog-answers', answer);
    return response.data;
  },

  getImport: async (id: number): Promise<SpoolCompatImportDetail> => {
    const response = await api.get<SpoolCompatImportDetail>(`/spools/imports/${id}`);
    return response.data;
  },

  previewImportMatch: async (id: number, filament_id: number): Promise<SpoolCompatImportPreview> => {
    const response = await api.post<SpoolCompatImportPreview>(`/spools/imports/${id}/preview`, { filament_id });
    return response.data;
  },

  resolveImport: async (id: number, filament_id: number, expected_revision: number, preview_token?: string): Promise<SpoolCompatImportResolveResult> => {
    const response = await api.post<SpoolCompatImportResolveResult>(`/spools/imports/${id}/resolve`, {
      filament_id,
      expected_revision,
      ...(preview_token ? { preview_token } : {}),
    });
    return response.data;
  },

  list: async (signal?: AbortSignal): Promise<UserSpool[]> => {
    const response = await api.get<UserSpool[]>('/spools', { signal });
    return response.data;
  },

  listForFilament: async (filament_id: number): Promise<UserSpool[]> => {
    const response = await api.get<UserSpool[]>('/spools', { params: { filament_id } });
    return response.data;
  },

  feed: async (params: SpoolFeedParams, signal?: AbortSignal): Promise<SpoolFeedResponse> => {
    const response = await api.get<SpoolFeedResponse>('/spools/feed', { params, signal });
    return response.data;
  },

  groups: async (params: SpoolGroupsParams, signal?: AbortSignal): Promise<SpoolGroupsResponse> => {
    const response = await api.get<SpoolGroupsResponse>('/spools/groups', { params, signal });
    return response.data;
  },

  listCollections: async (signal?: AbortSignal): Promise<SpoolCollection[]> => {
    const response = await api.get<SpoolCollection[]>('/spools/collections', { signal });
    return response.data;
  },

  createCollection: async (name: string): Promise<SpoolCollection> => {
    const response = await api.post<SpoolCollection>('/spools/collections', { name });
    return response.data;
  },

  renameCollection: async (id: number, name: string): Promise<SpoolCollection> => {
    const response = await api.patch<SpoolCollection>(`/spools/collections/${id}`, { name });
    return response.data;
  },

  deleteCollection: async (id: number): Promise<void> => {
    await api.delete(`/spools/collections/${id}`);
  },

  updateCollectionMembers: async (
    id: number,
    changes: { add?: number[]; remove?: number[] },
  ): Promise<SpoolCollection> => {
    const response = await api.post<SpoolCollection>(`/spools/collections/${id}/members`, {
      add: changes.add ?? [],
      remove: changes.remove ?? [],
    });
    return response.data;
  },

  get: async (id: number, signal?: AbortSignal): Promise<UserSpool> => {
    const response = await api.get<UserSpool>(`/spools/${id}`, { signal });
    return response.data;
  },

  usage: async (spoolId: number): Promise<SpoolUsageEvent[]> => {
    const response = await api.get<SpoolUsageEvent[]>(`/spools/${spoolId}/usage`);
    return response.data;
  },

  revertUsage: async (spoolId: number, eventId: number): Promise<SpoolUsageEvent> => {
    const response = await api.post<SpoolUsageEvent>(
      `/spools/${spoolId}/usage/${eventId}/revert`,
    );
    return response.data;
  },

  create: async (payload: SpoolCreatePayload): Promise<UserSpool> => {
    const response = await api.post<UserSpool>('/spools', payload);
    return response.data;
  },

  spending: async (months = 12): Promise<SpoolSpending> => {
    const response = await api.get<SpoolSpending>('/spools/spending', { params: { months } });
    return response.data;
  },

  batchLimit: async (): Promise<{ limit: number }> => {
    const response = await api.get<{ limit: number }>('/spools/batch-limit');
    return response.data;
  },

  createFromTag: async (payload: SpoolFromTagCreatePayload): Promise<UserSpool> => {
    const response = await api.post<UserSpool>('/spools/from-tag', payload);
    return response.data;
  },

  createBatch: async (payload: SpoolBatchCreatePayload): Promise<SpoolBatchCreateResult> => {
    const response = await api.post<SpoolBatchCreateResult>('/spools/batch', payload);
    return response.data;
  },

  update: async (id: number, payload: SpoolUpdatePayload): Promise<UserSpool> => {
    const response = await api.patch<UserSpool>(`/spools/${id}`, payload);
    return response.data;
  },

  use: async (id: number, delta_weight_g: number): Promise<UserSpool> => {
    const response = await api.post<UserSpool>(`/spools/${id}/use`, { delta_weight_g });
    return response.data;
  },

  delete: async (id: number): Promise<void> => {
    await api.delete(`/spools/${id}`);
  },

  previewImport: async (
    file: File,
    mapping?: SpoolImportColumnMapping,
  ): Promise<SpoolImportPreviewResponse> => {
    const form = new FormData();
    form.append('file', file);
    if (mapping) form.append('mapping', JSON.stringify(mapping));
    const response = await api.post<SpoolImportPreviewResponse>(
      '/spools/import/preview',
      form,
      { headers: { 'Content-Type': 'multipart/form-data' } },
    );
    return response.data;
  },

  importFile: async (
    file: File,
    fingerprints: string[],
    mapping?: SpoolImportColumnMapping,
  ): Promise<SpoolImportResponse> => {
    const form = new FormData();
    form.append('file', file);
    form.append('selected_fingerprints', JSON.stringify(fingerprints));
    if (mapping) form.append('mapping', JSON.stringify(mapping));
    const response = await api.post<SpoolImportResponse>(
      '/spools/import',
      form,
      { headers: { 'Content-Type': 'multipart/form-data' } },
    );
    return response.data;
  },

  previewSpoolManager: async (file: File): Promise<SpoolManagerPreviewResponse> => {
    const form = new FormData();
    form.append('file', file);
    const response = await api.post<SpoolManagerPreviewResponse>(
      '/spools/import/spoolmanager/preview',
      form,
      { headers: { 'Content-Type': 'multipart/form-data' } },
    );
    return response.data;
  },

  importSpoolManager: async (
    file: File,
    fingerprints: string[],
  ): Promise<SpoolManagerImportResponse> => {
    const form = new FormData();
    form.append('file', file);
    form.append('selected_fingerprints', JSON.stringify(fingerprints));
    const response = await api.post<SpoolManagerImportResponse>(
      '/spools/import/spoolmanager',
      form,
      { headers: { 'Content-Type': 'multipart/form-data' } },
    );
    return response.data;
  },
};

export const spoolQrAPI = {
  get: async (spoolId: number): Promise<UserSpoolQrIdentity> => {
    const response = await api.get<UserSpoolQrIdentity>(`/spools/${spoolId}/qr`);
    return response.data;
  },

  issue: async (spoolId: number): Promise<UserSpoolQrIdentity> => {
    const response = await api.post<UserSpoolQrIdentity>(`/spools/${spoolId}/qr/issue`);
    return response.data;
  },

  retire: async (spoolId: number, revision: number): Promise<UserSpoolQrIdentity> => {
    const response = await api.post<UserSpoolQrIdentity>(`/spools/${spoolId}/qr/retire`, { revision });
    return response.data;
  },

  restore: async (spoolId: number, revision: number): Promise<UserSpoolQrIdentity> => {
    const response = await api.post<UserSpoolQrIdentity>(`/spools/${spoolId}/qr/restore`, { revision });
    return response.data;
  },

  rotate: async (
    spoolId: number,
    revision: number,
    idempotencyKey: string,
  ): Promise<UserSpoolQrIdentity> => {
    const response = await api.post<UserSpoolQrIdentity>(`/spools/${spoolId}/qr/rotate`, {
      revision,
      idempotency_key: idempotencyKey,
    });
    return response.data;
  },
};

export const spoolTagsAPI = {
  list: async (spoolId?: number): Promise<SpoolTag[]> => {
    const response = await api.get<SpoolTag[]>('/spool-tags', {
      params: spoolId == null ? undefined : { spool_id: spoolId },
    });
    return response.data;
  },

  link: async (spoolId: number, payload: SpoolTagCreatePayload): Promise<SpoolTag> => {
    const response = await api.post<SpoolTag>(`/spool-tags/${spoolId}`, payload);
    return response.data;
  },

  unlink: async (spoolId: number, uid: string): Promise<void> => {
    await api.delete(`/spool-tags/${spoolId}/${encodeURIComponent(uid)}`);
  },

  resolve: async (uid: string): Promise<{
    uid: string;
    status: 'matched' | 'unlinked';
    spool_id: number | null;
  }> => {
    const response = await api.get('/spool-tags/resolve', { params: { uid } });
    return response.data;
  },

  /** Whose spool a read tag marks or, for a free tag, what filament its memory describes. */
  identify: async (tag: { uid: string; chip?: string | null; data?: string | null }): Promise<SpoolTagIdentity> => {
    const response = await api.post<SpoolTagIdentity>('/spool-tags/identify', {
      uid: tag.uid,
      chip: tag.chip ?? null,
      data: tag.data ?? null,
    });
    return response.data;
  },
};

// ── Devices API ──────────────────────────────────────────────────────────────

export interface UserPrinterDevice {
  id: number;
  logical_id: string;
  user_id: number;
  printer_id: number | null;
  name: string;
  device_fingerprint: string | null;
  supports_hh: boolean;
  gate_count: number | null;
  printer_hostname: string | null;
  has_api_key: boolean;
  last_seen_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface DeviceCreateWithKeyResponse {
  device: UserPrinterDevice;
  api_key: string;
}

export interface DeviceRegenerateKeyResponse {
  api_key: string;
}

/** gate_status from Happy Hare: -1=unknown, 0=empty, 1=available, 2=available from buffer */
export interface GateState {
  id: number;
  gate_index: number;
  preset_id: number | null;
  spool_id: number | null;
  hh_material: string | null;
  hh_color_hex: string | null;
  hh_status: number | null;
  source: 'hh_snapshot' | 'manual_orca' | 'web_manual' | 'provider_report';
  source_ts: string;
  is_active: boolean;
  updated_at: string;
}

export interface DeviceStateResponse {
  device: UserPrinterDevice;
  gates: GateState[];
}

export interface DeviceRegisterPayload {
  device_fingerprint: string;
  name: string;
  printer_id?: number | null;
  supports_hh?: boolean;
  gate_count?: number | null;
}

export interface SlotAssignPayload {
  expected_revision: number;
  expected_spool_id: number | null;
  preset_id?: number | null;
  spool_id?: number | null;
}

export interface SlotAssignmentExpectation {
  material_slot_id: number;
  expected_revision: number;
  expected_spool_id: number | null;
}

export interface MaterialSlotAssignment {
  id: number;
  preset_id: number | null;
  spool_id: number | null;
  source: string;
  source_ts: string;
  active: boolean;
}

export interface LegacySlotProjection {
  gate_state_id: number;
  preset_id: number | null;
  spool_id: number | null;
  source: string;
  source_ts: string;
  is_active: boolean;
  hh_material: string | null;
  hh_color_hex: string | null;
  hh_status: number | null;
  updated_at: string;
}

export interface MaterialSlot {
  id: number;
  provider_index: number;
  label: string | null;
  kind: string;
  active: boolean;
  user_visibility?: 'auto' | 'shown' | 'hidden' | null;
  displayed?: boolean;
  assignment_revision: number;
  assignment: MaterialSlotAssignment | null;
  observation?: MaterialSlotObservation | null;
  observations?: MaterialSlotObservation[];
  source_conflict?: MaterialSlotSourceConflict | null;
  legacy_projection: LegacySlotProjection | null;
}

export interface MaterialSlotSourceConflict {
  code: 'sources_disagree';
  fields: string[];
  sources: string[];
}

export interface MaterialSlotObservation {
  source: string;
  observed_at: string;
  received_at: string;
  present: boolean | null;
  active_feed: boolean | null;
  spool_id?: number | null;
  spool_identity_known?: boolean;
  tag_uid?: string | null;
  tag_technology?: SpoolTagTechnology | null;
  tag_format?: string | null;
  tag_match_status?: 'matched' | 'unlinked' | 'conflict' | null;
  material: string | null;
  /** The printer's own name for the filament ("PLA Matte"); shown, never compared. */
  material_name?: string | null;
  color_hex: string | null;
  /** Every colour of a spool of several, in order; shown, never compared. */
  color_hexes?: string[] | null;
  remaining_percent: number | null;
  remaining_grams: number | null;
}

export interface MaterialSystem {
  id: number;
  name: string;
  kind: string;
  provider: string;
  capabilities: string[];
  active: boolean;
  declared_slot_count: number | null;
  slots: MaterialSlot[];
}

export interface PhysicalPrinterConnector {
  id: number;
  material_system_id: number | null;
  provider: string;
  transport: string;
  source_instance_id?: string | null;
  capabilities: string[];
  active: boolean;
  last_seen_at: string | null;
  last_observation_at?: string | null;
  last_snapshot_sequence?: number | null;
  last_snapshot_source_instance_id?: string | null;
  topology_authority?: boolean;
  last_topology_at?: string | null;
  status_observation?: PhysicalPrinterStatusObservation | null;
}

export interface PrinterBridgeRecoveryCode {
  recovery_code: string;
  expires_at: string;
}

export interface PhysicalPrinterStatusObservation {
  source: string;
  observed_at: string;
  received_at: string;
  state: string;
  progress_percent: number | null;
  remaining_seconds: number | null;
  current_layer: number | null;
  total_layers: number | null;
  job_name: string | null;
  nozzle_temperature: number | null;
  nozzle_target_temperature: number | null;
  bed_temperature: number | null;
  bed_target_temperature: number | null;
  chamber_temperature: number | null;
  wifi_signal: string | null;
  error_code: string | null;
  /** Klipper only: Moonraker reaches FilamentHub through its [spoolman] section; null when unknown. */
  spoolman_connected?: boolean | null;
}

export interface PrinterSuggestion {
  id: number;
  name: string;
  catalog_printer_name: string | null;
  profile_names: string[];
  created_at: string;
  same_model_printer_ids: number[];
}

export interface PrinterUsageSetup {
  has_spools: boolean;
  last_usage_at: Record<number, string>;
}

export interface PhysicalPrinter {
  id: number;
  logical_id: string;
  printer_id: number | null;
  name: string;
  printer_profile_ids: number[];
  material_systems: MaterialSystem[];
  connectors: PhysicalPrinterConnector[];
  has_api_key: boolean;
  printer_hostname: string | null;
  reports_feed: boolean;
  last_seen_at: string | null;
  contact_channels?: ContactChannel[];
  created_at: string;
  updated_at: string;
  /** False for another workshop member's printer: set it up, but not remove it or see its connection. */
  is_mine?: boolean;
  owner_name?: string | null;
}

export interface OctoPrintToolSlotMapping {
  tool_index: number;
  slot_index: number;
}

export interface OctoPrintBridgeRoutingState {
  mode: 'manual' | 'tools';
  tool_slot_map: OctoPrintToolSlotMapping[];
  revision: number;
  applied_revision: number | null;
}

export interface OctoPrintBridgeStatus {
  configured: boolean;
  paired: boolean;
  pairing_expires_at: string | null;
  last_seen_at: string | null;
  reported_slot: {
    slot_index: number;
    source: 'manual_declaration' | 'tool_command' | 'device_observation' | 'legacy_unspecified';
    reported_at: string;
  } | null;
  instance_id: string | null;
  plugin_version: string | null;
  octoprint_version: string | null;
  routing: OctoPrintBridgeRoutingState;
}

export interface OctoPrintPairingCode {
  pairing_code: string;
  expires_at: string;
}

export interface PrinterBridgeStatus {
  configured: boolean;
  paired: boolean;
  pairing_expires_at: string | null;
  last_seen_at: string | null;
  last_observation_at: string | null;
  last_snapshot_sequence: number | null;
  last_snapshot_source_instance_id: string | null;
  source_instance_id: string | null;
  node_instance_id: string | null;
  provider: string;
  transport: PrinterBridgeTransport;
  capabilities: string[];
  /** Why the last setup ended without pairing, as the plugin reported it. */
  last_setup_report?: PrinterBridgeSetupReport | null;
}

export interface PrinterBridgeSetupReport {
  stage: string;
  /** The plugin's message key, e.g. bambuLanAuthRejected, or "cancelled". */
  code: string;
  reported_at: string;
}

export type PrinterBridgeTransport = 'orca_plugin_lan' | 'edge_agent';

export interface PrinterBridgePairingCode {
  pairing_code: string;
  expires_at: string;
}

/** What a machine costs to run, and what the calculator will charge for it. */
export interface PrinterEconomics {
  printer_id: number;
  configured: boolean;
  purchase_cost: number | null;
  residual_value: number | null;
  useful_life_hours: number | null;
  average_power_watts: number | null;
  power_hotend_w: number | null;
  power_bed_w: number | null;
  power_steppers_w: number | null;
  power_electronics_w: number | null;
  maintenance_cost_per_hour: number | null;
  machine_hour_rate: number | null;
  economics_currency: string | null;
  calculator_currency: string | null;
  depreciation_per_hour: number;
  electricity_per_hour: number;
  maintenance_per_hour: number;
  machine_cost_per_hour: number;
  effective_machine_hour_rate: number;
  rate_below_cost: boolean;
  calculator_printer_power_w: number;
  calculator_printing_rate_per_hour: number;
  calculator_amortization_rate_per_hour: number;
  calculator_electricity_cost_per_kwh: number;
  sources: Record<string, string>;
  applied_sources: Record<string, import('../types/api').EconomicsSource>;
  field_sources?: Record<string, import('../types/api').EconomicsSource>;
  readiness: import('../types/api').EconomicsReadiness;
}

export interface PrinterEconomicsUpdate {
  purchase_cost?: number | null;
  residual_value?: number | null;
  useful_life_hours?: number | null;
  average_power_watts?: number | null;
  power_hotend_w?: number | null;
  power_bed_w?: number | null;
  power_steppers_w?: number | null;
  power_electronics_w?: number | null;
  maintenance_cost_per_hour?: number | null;
  machine_hour_rate?: number | null;
  economics_currency?: string | null;
}

/** Starting numbers for a machine nobody has measured yet. */
export interface PrinterEconomicsSuggestion {
  printer_id: number;
  machine_class: string;
  confidence: string;
  vendor: string | null;
  model_name: string | null;
  bed_max_mm: number | null;
  extruders: number;
  usage: string;
  average_power_watts: number;
  power_hotend_w: number;
  power_bed_w: number;
  power_steppers_w: number;
  power_electronics_w: number;
  useful_life_hours: number;
  maintenance_cost_per_hour: number;
  orca_time_cost: number | null;
}

// Safe display view of a connection binding. The printer is identified by
// physical_printer_id; the endpoint is a volatile label, never identity.
export interface PrinterConnectionBinding {
  id: number;
  physical_printer_id: number;
  physical_printer_name: string;
  connection_ref: string | null;
  preset_name: string | null;
  provider: string | null;
  display_endpoint: string | null;
  endpoint_shared: boolean;
  last_seen_at: string;
  status?: 'bound' | 'conflict' | 'disconnected' | 'detached';
}

export interface PendingPrinterConnection {
  revision: string;
  id: number;
  preset_name: string | null;
  provider: string | null;
  candidate_printer_ids: number[];
  last_seen_at: string;
}

export interface PhysicalPrinterFeedResponse {
  items: PhysicalPrinter[];
  next_cursor: string | null;
  has_more: boolean;
  total: number;
}

export interface PrinterMergePreview {
  source_id: number;
  target_id: number;
  source_name: string;
  target_name: string;
  allowed: boolean;
  reason: 'source_connected' | 'source_loaded' | 'owner_decides' | 'facts_conflict' | null;
  revision: string;
  configurations: number;
  connections: number;
  history: number;
  /** Prints the kept card already holds: recorded twice, kept once. */
  repeated_prints: number;
}

/** Two workshop cards that recorded the same prints at the same time. */
/** Typical values of a material type; a group nobody published a value for gives null. */
export interface TypicalMaterialValues {
  material_type: string;
  density: number | null;
  density_group: string | null;
  nozzle_temp: number | null;
  nozzle_temp_low: number | null;
  nozzle_temp_high: number | null;
  nozzle_group: string | null;
  bed_temp: number | null;
  bed_temp_low: number | null;
  bed_temp_high: number | null;
  bed_group: string | null;
}

export interface DuplicatePrinterPair {
  printer_ids: [number, number];
  shared_prints: number;
}

/** What OrcaSlicer had selected at the last sync. */
export interface CurrentPrinterContext {
  printer_profile_id: number;
  physical_printer_id: number | null;
  preset_name: string | null;
  last_seen_at: string;
}

/** A machine the person installed in OrcaSlicer but has not registered here. */
export interface InstalledPrinterCandidate {
  model: string;
  printer_id: number | null;
  printer_profile_id: number | null;
  catalog_name: string | null;
  last_seen_at: string;
}

export interface DeviceUpdatePayload {
  name?: string | null;
  gate_count?: number | null;
  supports_hh?: boolean | null;
  printer_hostname?: string | null;
}

export const devicesAPI = {
  list: async (): Promise<UserPrinterDevice[]> => {
    const response = await api.get<UserPrinterDevice[]>('/devices');
    return response.data;
  },

  register: async (payload: DeviceRegisterPayload): Promise<UserPrinterDevice> => {
    const response = await api.post<UserPrinterDevice>('/devices/register-or-update', payload);
    return response.data;
  },

  update: async (id: number, payload: DeviceUpdatePayload): Promise<UserPrinterDevice> => {
    const response = await api.patch<UserPrinterDevice>(`/devices/${id}`, payload);
    return response.data;
  },

  getState: async (id: number): Promise<DeviceStateResponse> => {
    const response = await api.get<DeviceStateResponse>(`/devices/${id}/state`);
    return response.data;
  },

  createWithKey: async (
    name: string,
    printerId?: number,
    gateCount?: number,
  ): Promise<DeviceCreateWithKeyResponse> => {
    const response = await api.post<DeviceCreateWithKeyResponse>('/devices/create-with-key', {
      name,
      ...(printerId ? { printer_id: printerId } : {}),
      ...(gateCount ? { gate_count: gateCount } : {}),
    });
    return response.data;
  },

  regenerateKey: async (id: number): Promise<DeviceRegenerateKeyResponse> => {
    const response = await api.post<DeviceRegenerateKeyResponse>(`/devices/${id}/regenerate-key`);
    return response.data;
  },

  remove: async (id: number): Promise<void> => {
    await api.delete(`/devices/${id}`);
  },
};

export interface PrinterRecoveryProfileEntry {
  id: number;
  name: string;
  profile: Record<string, unknown>;
  content_hash: string;
  physical_printer_ids: number[];
  original_state: 'present' | 'missing' | 'unknown';
}

export interface PrinterRecoveryPlan {
  format: 'filamenthub.orcaslicer.printer-recovery';
  version: 1;
  scope: {
    owner_user_id: number;
    source_instance_id: string;
    account_id: string;
  };
  physical_printers: Array<{ id: number; name: string }>;
  machine_profiles: PrinterRecoveryProfileEntry[];
  process_profiles: PrinterRecoveryProfileEntry[];
}

export interface PrinterSetupConnection {
  source_instance_id: string;
  connection_ref: string;
  origin: 'orca_profile' | 'local_manual';
  provider: string;
  endpoint_token: string;
  /** The address alone, keyed by the plugin; tells one machine under several connection types. */
  host_token?: string;
  device_identity?: { kind: string; token: string };
  /** The same device signed with the workshop's key; finds a card another member already has. */
  shared_identity?: { kind: string; token: string };
}

export interface MaterialSystemCreate {
  name: string;
  kind: string;
  provider: string;
  capabilities: Array<'read' | 'write' | 'presence' | 'spool_identity' | 'consumption' | 'local_command'>;
  slot_count?: number;
  slots?: Array<{ provider_index: number; kind: string; label?: string | null }>;
}

export interface MaterialSystemUpdate {
  name?: string;
  slot_count?: number;
  kind?: string;
  provider?: string;
  slots?: NonNullable<MaterialSystemCreate['slots']>;
  expected_slots?: SlotAssignmentExpectation[];
}

export const physicalPrintersAPI = {
  usageSetup: async (signal?: AbortSignal): Promise<PrinterUsageSetup> => (
    await api.get<PrinterUsageSetup>('/physical-printers/usage-setup', { signal })
  ).data,
  revokeConnector: async (printerId: number, connectorId: number): Promise<PhysicalPrinter> => (
    await api.delete<PhysicalPrinter>(`/physical-printers/${printerId}/connectors/${connectorId}`)
  ).data,
  reconnectConnector: async (printerId: number, connectorId: number): Promise<PhysicalPrinter> => (
    await api.post<PhysicalPrinter>(`/physical-printers/${printerId}/connectors/${connectorId}/reconnect`)
  ).data,
  contactEvents: async (signal: AbortSignal): Promise<WebSocket> => {
    const { data } = await api.post<{ ticket: string }>('/physical-printers/contact-ticket', {}, { signal });
    if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
    const url = new URL(`${API_BASE_URL}/physical-printers/contact-events`, window.location.href);
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
    return new WebSocket(url, ['fh-contact-v1', `fh-ticket.${data.ticket}`]);
  },
  setupConnection: async (id: number, payload: {
    connection?: PrinterSetupConnection;
    material_system?: MaterialSystemCreate;
    material_system_id?: number;
    material_system_update?: MaterialSystemUpdate;
  }): Promise<PhysicalPrinter> => (
    await api.post<PhysicalPrinter>(`/physical-printers/${id}/connection-setup`, payload)
  ).data,
  pendingConnections: async (): Promise<PendingPrinterConnection[]> => (
    await api.get<PendingPrinterConnection[]>('/orcaslicer/printer-connections/pending')
  ).data,

  resolveConnection: async (id: number, physicalPrinterId: number | null, revision: string): Promise<void> => {
    await api.post(`/orcaslicer/printer-connections/pending/${id}/resolve`, {
      physical_printer_id: physicalPrinterId, create_new: physicalPrinterId === null, revision,
    });
  },

  suggestions: async (): Promise<PrinterSuggestion[]> => (
    await api.get<PrinterSuggestion[]>('/physical-printers/suggestions')
  ).data,
  /** Decide about several suggestions at once; every printer gets its own answer. */
  resolveSuggestions: async (
    items: Array<{ id: number; action: 'confirm' | 'dismiss' }>,
  ): Promise<Array<{ id: number; status: 'confirmed' | 'dismissed' | 'not_found' }>> => (
    await api.post('/physical-printers/suggestions/resolve', { items })
  ).data,
  confirm: async (id: number): Promise<void> => {
    await api.post(`/physical-printers/${id}/confirm`);
  },
  dismiss: async (id: number): Promise<void> => {
    await api.post(`/physical-printers/${id}/dismiss`);
  },
  previewMerge: async (sourceId: number, targetId: number): Promise<PrinterMergePreview> => (
    await api.get<PrinterMergePreview>(`/physical-printers/${sourceId}/merge-preview`, {
      params: { target_id: targetId },
    })
  ).data,

  merge: async (sourceId: number, targetId: number, revision: string): Promise<void> => {
    await api.post(`/physical-printers/${sourceId}/merge`, { target_id: targetId, revision });
  },
  listDuplicates: async (signal?: AbortSignal): Promise<DuplicatePrinterPair[]> => (
    await api.get<DuplicatePrinterPair[]>('/physical-printers/duplicates', { signal })
  ).data,
  answerDifferent: async (printerIds: number[]): Promise<void> => {
    await api.post('/physical-printers/duplicates/different', { printer_ids: printerIds });
  },
  list: async (signal?: AbortSignal): Promise<PhysicalPrinter[]> => {
    const response = await api.get<PhysicalPrinter[]>('/physical-printers', { signal });
    return response.data;
  },

  downloadOrcaBundle: async (physicalPrinterId: number): Promise<Blob> => {
    const response = await api.get<Blob>(
      `/physical-printers/${physicalPrinterId}/orcaslicer-bundle`,
      { params: { archive: true }, responseType: 'blob' },
    );
    return response.data;
  },

  getOrcaRecoveryPlan: async (
    sourceInstanceId: string,
    accountId: string,
    originalObservations: Partial<Record<'machine' | 'process', {
      complete: boolean;
      presentLocalProfileIds: string[];
    }>> = {},
  ): Promise<PrinterRecoveryPlan> => {
    const response = await api.post<PrinterRecoveryPlan>(
      '/physical-printers/orcaslicer-recovery-plan',
      {
        source_instance_id: sourceInstanceId,
        account_id: accountId,
        machine_snapshot_complete: originalObservations.machine?.complete ?? false,
        machine_present_local_profile_ids:
          originalObservations.machine?.presentLocalProfileIds ?? [],
        process_snapshot_complete: originalObservations.process?.complete ?? false,
        process_present_local_profile_ids:
          originalObservations.process?.presentLocalProfileIds ?? [],
      },
    );
    return response.data;
  },

  economics: async (printerId: number): Promise<PrinterEconomics> => {
    const response = await api.get<PrinterEconomics>(`/physical-printers/${printerId}/economics`);
    return response.data;
  },

  updateEconomics: async (
    printerId: number,
    payload: PrinterEconomicsUpdate,
  ): Promise<PrinterEconomics> => {
    const response = await api.patch<PrinterEconomics>(
      `/physical-printers/${printerId}/economics`,
      payload,
    );
    return response.data;
  },

  feed: async (
    params: { size?: number; cursor?: string },
    signal?: AbortSignal,
  ): Promise<PhysicalPrinterFeedResponse> => {
    const response = await api.get<PhysicalPrinterFeedResponse>('/physical-printers/feed', {
      params,
      signal,
    });
    return response.data;
  },

  get: async (physicalPrinterId: number, signal?: AbortSignal): Promise<PhysicalPrinter> => {
    const response = await api.get<PhysicalPrinter>(
      `/physical-printers/${physicalPrinterId}`,
      { signal },
    );
    return response.data;
  },

  applyEconomicsSuggestion: async (
    printerId: number,
    payload: {
      usage: 'occasional' | 'regular' | 'intensive';
      fields: Array<
        | 'average_power_watts'
        | 'power_hotend_w'
        | 'power_bed_w'
        | 'power_steppers_w'
        | 'power_electronics_w'
        | 'useful_life_hours'
      >;
    },
  ): Promise<PrinterEconomics> => {
    const response = await api.post<PrinterEconomics>(
      `/physical-printers/${printerId}/economics/apply-suggestion`,
      payload,
    );
    return response.data;
  },

  economicsSuggestion: async (
    printerId: number,
    usage: string,
  ): Promise<PrinterEconomicsSuggestion> => {
    const response = await api.get<PrinterEconomicsSuggestion>(
      `/physical-printers/${printerId}/economics/suggestion`,
      { params: { usage } },
    );
    return response.data;
  },

  listBindings: async (signal?: AbortSignal): Promise<PrinterConnectionBinding[]> => {
    const response = await api.get<PrinterConnectionBinding[]>(
      '/orcaslicer/printer-connections/bindings',
      { signal },
    );
    return response.data;
  },

  assignBinding: async (bindingId: number, physicalPrinterId: number): Promise<void> => {
    await api.patch(`/orcaslicer/printer-connections/bindings/${bindingId}`, {
      physical_printer_id: physicalPrinterId,
    });
  },

  listBindingsForSettings: async (signal?: AbortSignal): Promise<PrinterConnectionBinding[]> => {
    const response = await api.get<PrinterConnectionBinding[]>(
      '/orcaslicer/printer-connections/bindings',
      { params: { include_detached: true }, signal },
    );
    return response.data;
  },

  detachBinding: async (bindingId: number, physicalPrinterId: number): Promise<void> => {
    await api.delete(`/orcaslicer/printer-connections/bindings/${bindingId}`, {
      params: { physical_printer_id: physicalPrinterId },
    });
  },

  /** The machine selected in OrcaSlicer as of the last sync, if any. */
  getCurrent: async (signal?: AbortSignal): Promise<CurrentPrinterContext | null> => {
    const response = await api.get<CurrentPrinterContext | null>(
      '/orcaslicer/printer-connections/current',
      { signal },
    );
    return response.data;
  },

  /** Printer models installed in the user's OrcaSlicer but not registered here. */
  listInstalledCandidates: async (): Promise<InstalledPrinterCandidate[]> => {
    const response = await api.get<InstalledPrinterCandidate[]>(
      '/orcaslicer/printer-connections/installed-candidates',
    );
    return response.data;
  },

  create: async (payload: {
    name: string;
    printer_id?: number | null;
    printer_profile_ids?: number[];
    request_id?: string;
    material_system?: MaterialSystemCreate;
    connection?: PrinterSetupConnection;
  }): Promise<PhysicalPrinter> => {
    const response = await api.post<PhysicalPrinter>('/physical-printers', payload);
    return response.data;
  },

  update: async (
    physicalPrinterId: number,
    payload: { name?: string; printer_id?: number | null },
  ): Promise<PhysicalPrinter> => {
    const response = await api.patch<PhysicalPrinter>(
      `/physical-printers/${physicalPrinterId}`,
      payload,
    );
    return response.data;
  },

  remove: async (physicalPrinterId: number): Promise<void> => {
    await api.delete(`/physical-printers/${physicalPrinterId}`);
  },

  setConfigurations: async (
    physicalPrinterId: number,
    printerProfileIds: number[],
  ): Promise<PhysicalPrinter> => {
    const response = await api.put<PhysicalPrinter>(
      `/physical-printers/${physicalPrinterId}/configurations`,
      { printer_profile_ids: printerProfileIds },
    );
    return response.data;
  },

  assignSlot: async (
    physicalPrinterId: number,
    materialSlotId: number,
    payload: SlotAssignPayload,
  ): Promise<PhysicalPrinter> => {
    const response = await api.patch<PhysicalPrinter>(
      `/physical-printers/${physicalPrinterId}/material-slots/${materialSlotId}`,
      payload,
    );
    return response.data;
  },

  updateSystem: async (
    physicalPrinterId: number,
    materialSystemId: number,
    payload: MaterialSystemUpdate,
  ): Promise<PhysicalPrinter> => {
    const response = await api.patch<PhysicalPrinter>(
      `/physical-printers/${physicalPrinterId}/material-systems/${materialSystemId}`,
      payload,
    );
    return response.data;
  },

  createSystem: async (
    physicalPrinterId: number,
    payload: {
      name: string;
      kind: string;
      provider: string;
      capabilities: Array<'read' | 'write' | 'presence' | 'spool_identity' | 'consumption' | 'local_command'>;
      slot_count?: number;
    },
  ): Promise<PhysicalPrinter> => {
    const response = await api.post<PhysicalPrinter>(
      `/physical-printers/${physicalPrinterId}/material-systems`,
      payload,
    );
    return response.data;
  },

  deleteSystem: async (
    physicalPrinterId: number,
    materialSystemId: number,
  ): Promise<PhysicalPrinter> => {
    const response = await api.delete<PhysicalPrinter>(
      `/physical-printers/${physicalPrinterId}/material-systems/${materialSystemId}`,
    );
    return response.data;
  },

  clearSystem: async (
    physicalPrinterId: number,
    materialSystemId: number,
    slots: SlotAssignmentExpectation[],
  ): Promise<PhysicalPrinter> => {
    const response = await api.post<PhysicalPrinter>(
      `/physical-printers/${physicalPrinterId}/material-systems/${materialSystemId}/clear`,
      { slots },
    );
    return response.data;
  },
};

export const octoprintBridgeAPI = {
  status: async (
    physicalPrinterId: number,
    materialSystemId: number,
  ): Promise<OctoPrintBridgeStatus> => {
    const response = await api.get<OctoPrintBridgeStatus>(
      `/octoprint-bridge/connections/${physicalPrinterId}/${materialSystemId}`,
    );
    return response.data;
  },

  issuePairingCode: async (
    physicalPrinterId: number,
    materialSystemId: number,
  ): Promise<OctoPrintPairingCode> => {
    const response = await api.post<OctoPrintPairingCode>(
      `/octoprint-bridge/connections/${physicalPrinterId}/${materialSystemId}/pairing-code`,
    );
    return response.data;
  },

  updateRouting: async (
    physicalPrinterId: number,
    materialSystemId: number,
    payload: {
      mode: 'manual' | 'tools';
      tool_slot_map: OctoPrintToolSlotMapping[];
      expected_revision: number;
    },
  ): Promise<OctoPrintBridgeRoutingState> => {
    const response = await api.put<OctoPrintBridgeRoutingState>(
      `/octoprint-bridge/connections/${physicalPrinterId}/${materialSystemId}/routing`,
      payload,
    );
    return response.data;
  },

  revoke: async (
    physicalPrinterId: number,
    materialSystemId: number,
  ): Promise<void> => {
    await api.delete(
      `/octoprint-bridge/connections/${physicalPrinterId}/${materialSystemId}`,
    );
  },
};

export const printerBridgeAPI = {
  recoverConnector: async (connectorId: number): Promise<PrinterBridgeRecoveryCode> => {
    const response = await api.post<PrinterBridgeRecoveryCode>(
      `/printer-bridge/connectors/${connectorId}/recovery-code`,
    );
    return response.data;
  },
  revoke: async (
    physicalPrinterId: number,
    materialSystemId: number,
    transport: PrinterBridgeTransport = 'edge_agent',
  ): Promise<void> => {
    await api.delete(`/printer-bridge/connections/${physicalPrinterId}/${materialSystemId}`,
      { params: { transport } });
  },

  status: async (
    physicalPrinterId: number,
    materialSystemId: number,
    transport: PrinterBridgeTransport = 'orca_plugin_lan',
  ): Promise<PrinterBridgeStatus> => {
    const response = await api.get<PrinterBridgeStatus>(
      `/printer-bridge/connections/${physicalPrinterId}/${materialSystemId}`,
      { params: { transport } },
    );
    return response.data;
  },

  issuePairingCode: async (
    physicalPrinterId: number,
    materialSystemId: number,
    transport: PrinterBridgeTransport = 'orca_plugin_lan',
  ): Promise<PrinterBridgePairingCode> => {
    const response = await api.post<PrinterBridgePairingCode>(
      `/printer-bridge/connections/${physicalPrinterId}/${materialSystemId}/pairing-code`,
      undefined,
      { params: { transport } },
    );
    return response.data;
  },
};

export interface ClientErrorReport {
  message: string;
  stack: string;
  component_stack: string;
  path: string;
  build: string;
}

export const clientErrorsAPI = {
  /** Tell the server that a page failed to render in this browser. */
  report: async (report: ClientErrorReport): Promise<void> => {
    await api.post('/client-errors', report);
  },
};

export interface TextReviewFlag {
  id: number;
  entity_type: 'filament' | 'brand' | 'filament_review' | 'user' | 'preset_version' | string;
  entity_id: number;
  entity_label: string | null;
  entity_url: string | null;
  can_hide: boolean;
  /** The server corrects this text itself (reviews, version labels, account names). */
  can_edit: boolean;
  can_clear: boolean;
  field_name: string;
  text_snapshot: string;
  matched_word: string | null;
  language: string | null;
  reason: string;
  status: 'open' | 'cleared' | 'removed';
  author_user_id: number | null;
  author_username: string | null;
  resolved_by_user_id: number | null;
  resolved_at: string | null;
  created_at: string;
}

export type WordSubstituteInput = Omit<WordSubstitute, 'id'>;

/** A word administrators added on top of the built-in lists: hard refuses, soft sends to review. */
export interface ModerationWord {
  id: number;
  word: string;
  language: 'ru' | 'en' | 'zh';
  severity: 'hard' | 'soft';
  created_at: string;
  updated_at: string;
}

export type ModerationWordInput = Pick<ModerationWord, 'word' | 'language' | 'severity'>;

/** Display-time word substitutes and the text review queue. */
export const textModerationAPI = {
  publicSubstitutes: async (): Promise<WordSubstitute[]> => {
    const response = await api.get<WordSubstitute[]>('/word-substitutes');
    return response.data;
  },
  listSubstitutes: async (): Promise<WordSubstitute[]> => {
    const response = await api.get<WordSubstitute[]>('/admin/word-substitutes');
    return response.data;
  },
  createSubstitute: async (data: WordSubstituteInput): Promise<WordSubstitute> => {
    const response = await api.post<WordSubstitute>('/admin/word-substitutes', data);
    return response.data;
  },
  updateSubstitute: async (id: number, data: Partial<WordSubstituteInput>): Promise<WordSubstitute> => {
    const response = await api.patch<WordSubstitute>(`/admin/word-substitutes/${id}`, data);
    return response.data;
  },
  deleteSubstitute: async (id: number): Promise<void> => {
    await api.delete(`/admin/word-substitutes/${id}`);
  },
  listFlags: async (
    status: 'open' | 'cleared' | 'removed',
    page = 1,
  ): Promise<{ items: TextReviewFlag[]; total: number; page: number; size: number }> => {
    const response = await api.get('/admin/text-review-flags', { params: { status, page, size: 50 } });
    return response.data;
  },
  resolveFlag: async (
    id: number,
    decision: 'keep' | 'hide' | 'edit' | 'clear',
    text?: string,
  ): Promise<TextReviewFlag> => {
    const response = await api.post<TextReviewFlag>(`/admin/text-review-flags/${id}/resolve`, { decision, text });
    return response.data;
  },
  listWords: async (
    params: { page?: number; search?: string } = {},
  ): Promise<{ items: ModerationWord[]; total: number; page: number; size: number; pages: number }> => {
    const response = await api.get('/admin/bad-words', { params: { size: 50, ...params } });
    return response.data;
  },
  createWord: async (data: ModerationWordInput): Promise<ModerationWord> => {
    const response = await api.post<ModerationWord>('/admin/bad-words', data);
    return response.data;
  },
  updateWord: async (id: number, data: Partial<ModerationWordInput>): Promise<ModerationWord> => {
    const response = await api.patch<ModerationWord>(`/admin/bad-words/${id}`, data);
    return response.data;
  },
  deleteWord: async (id: number): Promise<void> => {
    await api.delete(`/admin/bad-words/${id}`);
  },
};

export default api;
