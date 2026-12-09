/** Shared by the agent admin screens; kept apart from components for fast refresh. */

export const AGENT_KEYS_QUERY = 'agent-service-accounts';
export const DEFAULT_SCOPES = ['catalog:draft'];

const API_PREFIX = '/api/v1';

/** Routes each scope opens, in the order an agent would use them. */
const SCOPE_ROUTES: Record<string, string[]> = {
  'catalog:draft': [
    'Create a catalog proposal: POST  {base}/service/catalog/curation/proposals',
    'List your proposals:       GET   {base}/service/catalog/curation/proposals',
    'Read one:                  GET   {base}/service/catalog/curation/proposals/{id}',
    'Edit a draft:              PATCH {base}/service/catalog/curation/proposals/{id}  (send the current "revision" in the JSON body)',
  ],
};

/** i18next reads ':' as a namespace separator, so scope names become key-safe. */
export const scopeKey = (scope: string) => scope.replace(/[^a-z0-9]+/gi, '_');

/** Plain English on purpose: this text is pasted into the agent's own tooling. */
export function buildAgentInstructions(origin: string, token: string, scopes: string[]): string {
  const base = `${origin}${API_PREFIX}`;
  const routes = scopes.flatMap((scope) => (SCOPE_ROUTES[scope] ?? []).map((line) => line.split('{base}').join(base)));
  return [
    'FilamentHub agent access',
    '',
    `Base URL: ${base}`,
    `Authorization: Bearer ${token}`,
    `Scopes: ${scopes.length ? scopes.join(', ') : 'none (the key is suspended)'}`,
    '',
    ...routes,
    ...(routes.length ? [''] : []),
    'The key works only within its scopes. Anything users see is reviewed and sent by an administrator.',
  ].join('\n');
}
