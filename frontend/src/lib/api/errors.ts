// Единый разбор ошибок API (docs/API_SPECIFICATION.md §1.7).
export interface ApiFieldError { field: string; code: string; message: string }

export type ApiErrorKind =
  | "unauthenticated" | "invalid_code" | "two_factor_required" | "step_up_required" | "forbidden" | "not_found"
  | "conflict" | "validation" | "business_rule" | "rate_limited" | "unavailable" | "network" | "unknown";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly kind: ApiErrorKind;
  readonly details: readonly ApiFieldError[];
  readonly requestId: string | null;
  readonly retryAfterSeconds: number | null;

  constructor(init: { status: number; code: string; message: string; details?: readonly ApiFieldError[]; requestId?: string | null; retryAfterSeconds?: number | null }) {
    super(init.message);
    this.name = "ApiError";
    this.status = init.status;
    this.code = init.code;
    this.kind = classify(init.status, init.code);
    this.details = init.details ?? [];
    this.requestId = init.requestId ?? null;
    this.retryAfterSeconds = init.retryAfterSeconds ?? null;
  }

  fieldErrors(): Record<string, string> {
    return Object.fromEntries(this.details.filter((d) => d.field).map((d) => [d.field, d.message]));
  }
}

export function classify(status: number, code: string): ApiErrorKind {
  if (status === 0) return "network";
  // Неверный код второго фактора — не потеря сессии: пользователь остаётся на шаге ввода кода.
  if (status === 401 && (code === "invalid_mfa_code" || code === "invalid_otp")) return "invalid_code";
  if (status === 401) return code === "two_factor_required" ? "two_factor_required" : "unauthenticated";
  if (status === 403) return code === "step_up_required" || code === "fresh_mfa_required" ? "step_up_required" : "forbidden";
  if (status === 404) return "not_found";
  if (status === 409 || status === 412) return "conflict";
  if (status === 400 || status === 413 || status === 415) return "validation";
  if (status === 422) return "business_rule";
  if (status === 429) return "rate_limited";
  if (status === 503) return "unavailable";
  return "unknown";
}

function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null;
}

/**
 * Ошибки полей приходят в двух видах: список {field, code, message} (контракт §1.7)
 * и словарь DRF {поле: [сообщения]} (фактический ответ backend на ошибку проверки данных).
 */
export function parseDetails(raw: unknown): ApiFieldError[] {
  if (Array.isArray(raw)) {
    return raw.filter(isRecord).map((d) => ({
      field: typeof d.field === "string" ? d.field : "",
      code: typeof d.code === "string" ? d.code : "",
      message: typeof d.message === "string" ? d.message : "",
    }));
  }
  if (isRecord(raw)) {
    return Object.entries(raw).flatMap(([field, value]) => {
      const list = Array.isArray(value) ? value : [value];
      const message = list.filter((m): m is string => typeof m === "string").join(" ");
      return message ? [{ field: field === "non_field_errors" ? "" : field, code: "", message }] : [];
    });
  }
  return [];
}

/** Строит ApiError из статуса и тела ответа. Тело недоверенное: любое поле может отсутствовать. */
export function parseApiError(status: number, body: unknown, headers?: { get(name: string): string | null }): ApiError {
  const err = isRecord(body) && isRecord(body.error) ? body.error : {};
  const code = typeof err.code === "string" && err.code ? err.code : `http_${status}`;
  const message = typeof err.message === "string" ? err.message : "";
  const details = parseDetails(err.details);
  const requestId = typeof err.request_id === "string" ? err.request_id : headers?.get("x-request-id") ?? null;
  const retryRaw = headers?.get("retry-after");
  const retryAfterSeconds = retryRaw && /^\d+$/.test(retryRaw) ? parseInt(retryRaw, 10) : null;
  return new ApiError({ status, code, message, details, requestId, retryAfterSeconds });
}

export function networkError(): ApiError {
  return new ApiError({ status: 0, code: "network_error", message: "" });
}
