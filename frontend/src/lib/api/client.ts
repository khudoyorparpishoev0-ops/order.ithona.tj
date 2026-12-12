"use client";
import { ApiError, networkError, parseApiError } from "./errors";

export const API_PREFIX = "/api/v1";
const UNSAFE = new Set(["POST", "PUT", "PATCH", "DELETE"]);

export function readCookie(name: string, source: string = typeof document === "undefined" ? "" : document.cookie): string | null {
  for (const part of source.split(";")) {
    const [k, ...rest] = part.trim().split("=");
    if (k === name) return decodeURIComponent(rest.join("="));
  }
  return null;
}

/** Ключ идемпотентности создаётся при открытии формы, а не при нажатии кнопки: повторная отправка использует тот же ключ. */
export function newIdempotencyKey(): string {
  return crypto.randomUUID();
}

export interface ApiRequest {
  method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE";
  body?: unknown;
  idempotencyKey?: string;
  ifMatch?: number;
  locale?: string;
  signal?: AbortSignal;
  /** Не открывать диалог повторного подтверждения (используется самим диалогом). */
  noStepUp?: boolean;
}

export function buildHeaders(req: ApiRequest, csrfToken: string | null): Record<string, string> {
  const method = req.method ?? "GET";
  const headers: Record<string, string> = { Accept: "application/json" };
  if (req.locale) headers["Accept-Language"] = req.locale;
  if (req.body !== undefined) headers["Content-Type"] = "application/json";
  if (UNSAFE.has(method)) {
    if (csrfToken) headers["X-CSRFToken"] = csrfToken;
    if (req.idempotencyKey) headers["Idempotency-Key"] = req.idempotencyKey;
  }
  if (req.ifMatch !== undefined) headers["If-Match"] = `"${req.ifMatch}"`;
  return headers;
}

let csrfInFlight: Promise<void> | null = null;

/**
 * Перед первым изменяющим запросом клиент получает CSRF-токен: GET /auth/csrf выставляет cookie csrftoken.
 * Параллельные запросы ждут один и тот же вызов.
 */
export async function ensureCsrf(force = false): Promise<string | null> {
  if (!force) {
    const existing = readCookie("csrftoken");
    if (existing) return existing;
  }
  csrfInFlight ??= fetch(`${API_PREFIX}/auth/csrf`, { credentials: "same-origin", cache: "no-store", headers: { Accept: "application/json" } })
    .then(() => undefined, () => undefined)
    .finally(() => {
      csrfInFlight = null;
    });
  await csrfInFlight;
  return readCookie("csrftoken");
}

/** Обработчик «требуется свежий 2FA»: показывает диалог и возвращает true, если пользователь подтвердил код. */
export type StepUpHandler = () => Promise<boolean>;
let stepUpHandler: StepUpHandler | null = null;
export function setStepUpHandler(handler: StepUpHandler | null): void {
  stepUpHandler = handler;
}

async function send(path: string, req: ApiRequest, forceCsrf: boolean): Promise<Response> {
  const method = req.method ?? "GET";
  const csrf = UNSAFE.has(method) ? await ensureCsrf(forceCsrf) : readCookie("csrftoken");
  try {
    return await fetch(`${API_PREFIX}${path}`, {
      method,
      headers: buildHeaders(req, csrf),
      body: req.body === undefined ? undefined : JSON.stringify(req.body),
      credentials: "same-origin",
      cache: "no-store",
      signal: req.signal,
    });
  } catch {
    throw networkError();
  }
}

async function readResult<T>(res: Response): Promise<T> {
  if (res.status === 204) return undefined as T;
  let body: unknown = null;
  try {
    body = await res.json();
  } catch {
    body = null;
  }
  if (!res.ok) throw parseApiError(res.status, body, res.headers);
  return body as T;
}

/**
 * Отказ по CSRF. Django отвечает HTML-страницей 403 (код http_403), DRF — permission_denied с текстом «CSRF Failed: …».
 */
export function isCsrfFailure(err: ApiError): boolean {
  if (err.status !== 403) return false;
  return err.code === "csrf_failed" || err.code === "http_403" || (err.code === "permission_denied" && /^CSRF Failed/i.test(err.message));
}

/** Общий порядок запроса: один повтор при устаревшем CSRF-токене и один — после подтверждения второго фактора. */
async function withRetries<T>(path: string, req: ApiRequest, read: (res: Response) => Promise<T>): Promise<T> {
  try {
    return await read(await send(path, req, false));
  } catch (err) {
    if (!(err instanceof ApiError)) throw err;
    // Токен мог устареть (новая сессия после входа): один повтор со свежим токеном.
    // Ключ идемпотентности тот же, поэтому повтор не создаёт вторую операцию.
    if (isCsrfFailure(err) && UNSAFE.has(req.method ?? "GET")) {
      return read(await send(path, req, true));
    }
    if (err.kind === "step_up_required" && !req.noStepUp && stepUpHandler) {
      if (await stepUpHandler()) return read(await send(path, req, false));
    }
    throw err;
  }
}

export async function apiFetch<T>(path: string, req: ApiRequest = {}): Promise<T> {
  return withRetries<T>(path, req, readResult);
}

/** Имя файла из заголовка Content-Disposition; только безопасные символы, иначе запасное имя. */
export function fileNameFrom(header: string | null, fallback: string): string {
  const name = /filename="?([^";]+)"?/i.exec(header ?? "")?.[1]?.trim() ?? "";
  return /^[\w.-]{1,120}$/.test(name) ? name : fallback;
}

async function readFile(res: Response): Promise<{ blob: Blob; filename: string | null }> {
  if (!res.ok) {
    let body: unknown = null;
    try {
      body = await res.json();
    } catch {
      body = null;
    }
    throw parseApiError(res.status, body, res.headers);
  }
  return { blob: await res.blob(), filename: res.headers.get("Content-Disposition") };
}

/**
 * Файл от сервера (экспорт отчёта). Права, свежий второй фактор и запись в аудит — на сервере; клиент лишь
 * сохраняет полученный файл. Ссылка на содержимое живёт в памяти вкладки и сразу освобождается.
 */
export async function apiDownload(path: string, req: ApiRequest, fallbackName: string): Promise<string> {
  const { blob, filename } = await withRetries(path, req, readFile);
  const name = fileNameFrom(filename, fallbackName);
  const href = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = href;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(href);
  return name;
}

export { ApiError };
