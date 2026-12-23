import type { TFunction } from "i18next";
import { apiErrorDetail, apiErrorStatus } from "./apiErrorDetail";

interface ValidationIssue {
  type?: string;
  loc?: unknown[];
  msg?: string;
  ctx?: Record<string, unknown>;
}

/** What the server's field checks are called in `apiErrors.validation`. */
const VALIDATION_REASONS: Record<string, string> = {
  missing: "required",
  string_too_short: "tooShort",
  string_too_long: "tooLong",
  greater_than: "greaterThan",
  greater_than_equal: "atLeast",
  less_than: "lessThan",
  less_than_equal: "atMost",
  finite_number: "number",
};

function validationReason({ type = "", msg = "", ctx }: ValidationIssue): string {
  if (type === "string_too_short" && ctx?.min_length === 1) return "required";
  if (VALIDATION_REASONS[type]) return VALIDATION_REASONS[type];
  if (/^(int|float|decimal)_/.test(type)) return "number";
  if (type.startsWith("url_")) return "url";
  if (msg.includes("email address")) return "email";
  return "invalid";
}

/** Say which field is wrong and why; the server names both in English only. */
function translateValidationIssue(
  t: TFunction,
  issue: ValidationIssue,
  fallback?: string,
): string {
  const code = /\bERR_[A-Z_]+\b/.exec(issue.msg ?? "")?.[0];
  if (code) return translateApiError(t, code, fallback);

  const field = issue.loc?.slice(1).filter((part) => typeof part === "string").at(-1);
  const reason = validationReason(issue);
  // A check of the whole form names no field, and its text is meant for developers.
  if (!field && reason === "invalid") return fallback ?? t("apiErrors.validation.form");

  const fieldKey = `fieldNames.${field}`;
  const fieldName = t(fieldKey);
  return t("apiErrors.validation.message", {
    field: fieldName === fieldKey ? t("fieldNames.field") : fieldName,
    reason: t(`apiErrors.validation.${reason}`, issue.ctx ?? {}),
  });
}

/** The code for a refusal the server did not explain, judged by its status alone. */
function unexplainedRefusal(status: number | undefined): string | undefined {
  if (status === 429) return "ERR_TOO_MANY_REQUESTS";
  if (status === 502 || status === 503 || status === 504) return "ERR_REQUEST_TIMEOUT";
  return status !== undefined && status >= 500 ? "ERR_INTERNAL_ERROR" : undefined;
}

/** What went wrong, read from the caught error; a crash's own text is for developers. */
function caughtDetail(error: unknown, fallback?: string): unknown {
  const status = apiErrorStatus(error);
  const detail = apiErrorDetail(error);
  const crashed = status !== undefined && status >= 500;
  if (typeof detail === "object" && detail !== null) return detail;
  if (typeof detail === "string" && (detail.startsWith("ERR_") || !crashed)) return detail;
  return crashed && fallback ? undefined : unexplainedRefusal(status);
}

/**
 * Translate an API error into a localized string.
 *
 * Takes either the caught error itself or the `detail` of its response, so a caller
 * cannot lose the reason by passing the wrong one.
 *
 * Supported formats of the detail:
 *  - { code: "ERR_...", params?: {...} }  → new structured error
 *  - "ERR_..."  string                   → new code-only error
 *  - plain string (no ERR_ prefix)       → legacy Russian text (backward compat)
 *  - array                               → Pydantic validation (first field)
 *  - null / undefined                    → fallback
 */
export function translateApiError(
  t: TFunction,
  errorOrDetail: unknown,
  fallback?: string,
): string {
  const caught = errorOrDetail instanceof Error
    || (typeof errorOrDetail === "object" && errorOrDetail !== null && "response" in errorOrDetail);
  const detail = caught ? caughtDetail(errorOrDetail, fallback) : errorOrDetail;

  if (detail == null) {
    return fallback ?? t("apiErrors.UNKNOWN_ERROR");
  }

  // Pydantic validation errors (array of { loc, msg, type })
  if (Array.isArray(detail)) {
    const first = detail[0];
    if (first && typeof first === "object" && "msg" in first) {
      return translateValidationIssue(t, first as ValidationIssue, fallback);
    }
    return fallback ?? t("apiErrors.UNKNOWN_ERROR");
  }

  // Structured error: { code: "ERR_...", params?: {...} }
  if (typeof detail === "object" && "code" in detail) {
    const { code, params } = detail as { code: string; params?: Record<string, unknown> };
    // Translate field_name param if present (backend sends keys like "username", "brand_name")
    const translatedParams = params ? { ...params } : {};
    if (translatedParams.field_name && typeof translatedParams.field_name === "string") {
      const fieldKey = `fieldNames.${translatedParams.field_name}`;
      const fieldTranslated = t(fieldKey);
      if (fieldTranslated !== fieldKey) {
        translatedParams.field_name = fieldTranslated;
      }
    }
    const key = `apiErrors.${code}`;
    const translated = t(key, translatedParams);
    // If i18next returns the key itself, the translation is missing → use fallback
    if (translated === key) {
      return fallback ?? code;
    }
    return translated;
  }

  // String error
  if (typeof detail === "string") {
    // New code-only format: "ERR_..."
    if (detail.startsWith("ERR_")) {
      const key = `apiErrors.${detail}`;
      const translated = t(key);
      if (translated === key) {
        return fallback ?? detail;
      }
      return translated;
    }
    // Legacy Russian text — return as-is for backward compatibility
    return detail;
  }

  return fallback ?? t("apiErrors.UNKNOWN_ERROR");
}
