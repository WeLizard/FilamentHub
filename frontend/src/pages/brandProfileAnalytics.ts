import type { BrandMonthlyRegisteredSpools } from '../types/api';

export function formatBrandAnalyticsMonth(month: string, locale: string): string {
  const match = /^(\d{4})-(\d{2})$/.exec(month);
  if (!match) return month;

  const year = Number(match[1]);
  const monthIndex = Number(match[2]) - 1;
  if (monthIndex < 0 || monthIndex > 11) return month;

  return new Intl.DateTimeFormat(locale, {
    month: 'long',
    year: 'numeric',
    timeZone: 'UTC',
  }).format(new Date(Date.UTC(year, monthIndex, 1)));
}

export function formatBrandAnalyticsCapturedAt(capturedAt: string, locale: string): string {
  const date = new Date(capturedAt);
  if (Number.isNaN(date.getTime())) return capturedAt;

  return new Intl.DateTimeFormat(locale, {
    dateStyle: 'medium',
    timeStyle: 'short',
    timeZone: 'UTC',
  }).format(date);
}

export function getMonthlyRegisteredSpoolsValue(
  metric: BrandMonthlyRegisteredSpools,
  locale: string,
  translate: (key: string) => string,
): string {
  if (metric.status === 'insufficient_cohort') {
    return translate('brandProfile.monthlyRegisteredSpoolsInsufficient');
  }
  if (metric.status === 'unavailable_scope') {
    return translate('brandProfile.monthlyRegisteredSpoolsUnavailableScope');
  }
  return metric.value === null ? '—' : new Intl.NumberFormat(locale).format(metric.value);
}
