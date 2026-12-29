import type { TFunction } from 'i18next';
import { useTranslation } from 'react-i18next';
import { useQuery, useQueryClient } from '@tanstack/react-query';

import {
  stockAlertsAPI,
  type StockAlertRule,
  type StockAlertRulePayload,
  type StockAlertRules,
} from '../api/client';
import { toast } from '../components/Toast';
import { stockAlertQueryKeys } from '../utils/spoolQueries';
import { translateApiError } from '../utils/translateApiError';

const FALLBACK_THRESHOLD_G = 100;
export type SpoolAlertState = 'own' | 'default' | 'off';

const sameTarget = (rule: StockAlertRule, payload: Pick<StockAlertRulePayload, 'scope' | 'spool_id' | 'material_key'>) => (
  rule.scope === payload.scope
  && (payload.scope !== 'spool' || rule.spool_id === payload.spool_id)
  && (payload.scope !== 'material' || rule.material_key === payload.material_key)
);

function showError(t: TFunction, error: unknown) {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  toast.error(translateApiError(t, detail), undefined, 'stock-alerts');
}

export function useStockAlertRules(userId: number | null | undefined) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const queryKey = stockAlertQueryKeys.rules(userId);
  const query = useQuery({
    queryKey,
    queryFn: ({ signal }) => stockAlertsAPI.rules(signal),
    enabled: !!userId,
    staleTime: 60_000,
  });
  const data = query.data;
  const defaultThreshold = data?.default_threshold_g ?? FALLBACK_THRESHOLD_G;
  const allRule = data?.rules.find((rule) => rule.scope === 'all') ?? null;
  const accountEnabled = !!allRule?.enabled;
  const accountThreshold = allRule?.threshold_g ?? defaultThreshold;

  const spoolRule = (spoolId: number) => data?.rules.find(
    (rule) => rule.scope === 'spool' && rule.spool_id === spoolId && rule.enabled,
  ) ?? null;
  const materialRule = (key: string) => data?.rules.find(
    (rule) => rule.scope === 'material' && rule.material_key === key && rule.enabled,
  ) ?? null;
  const spoolState = (spoolId: number): SpoolAlertState => {
    if (spoolRule(spoolId)) return 'own';
    return accountEnabled ? 'default' : 'off';
  };

  const writeRule = (payload: StockAlertRulePayload, id: number) => {
    queryClient.setQueryData<StockAlertRules>(queryKey, (prev) => {
      const base = prev ?? { default_threshold_g: defaultThreshold, rules: [] };
      const next: StockAlertRule = {
        id,
        scope: payload.scope,
        spool_id: payload.spool_id ?? null,
        material_key: payload.material_key ?? null,
        threshold_g: payload.threshold_g,
        enabled: payload.enabled,
      };
      const index = base.rules.findIndex((rule) => rule.id === id || sameTarget(rule, payload));
      const rules = [...base.rules];
      if (index >= 0) rules[index] = next;
      else rules.push(next);
      return { ...base, rules };
    });
  };

  const save = async (payload: StockAlertRulePayload): Promise<boolean> => {
    const snapshot = queryClient.getQueryData<StockAlertRules>(queryKey);
    const existing = snapshot?.rules.find((rule) => sameTarget(rule, payload));
    writeRule(payload, existing?.id ?? -1);
    try {
      const saved = await stockAlertsAPI.saveRule(payload);
      writeRule({ ...payload, threshold_g: saved.threshold_g, enabled: saved.enabled }, saved.id);
      return true;
    } catch (error) {
      queryClient.setQueryData(queryKey, snapshot);
      showError(t, error);
      return false;
    }
  };

  const remove = async (rule: StockAlertRule): Promise<boolean> => {
    const snapshot = queryClient.getQueryData<StockAlertRules>(queryKey);
    queryClient.setQueryData<StockAlertRules>(queryKey, (prev) => prev && ({
      ...prev,
      rules: prev.rules.map((item) => (item.id === rule.id ? { ...item, enabled: false } : item)),
    }));
    try {
      await stockAlertsAPI.deleteRule(rule.id);
      return true;
    } catch (error) {
      queryClient.setQueryData(queryKey, snapshot);
      showError(t, error);
      return false;
    }
  };

  return {
    isLoading: query.isPending,
    defaultThreshold,
    accountEnabled,
    accountThreshold,
    spoolRule,
    materialRule,
    spoolState,
    save,
    remove,
  };
}

export type StockAlertRulesApi = ReturnType<typeof useStockAlertRules>;
