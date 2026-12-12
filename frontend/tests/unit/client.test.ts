import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { apiFetch, ensureCsrf, isCsrfFailure, setStepUpHandler } from "@/lib/api/client";
import { ApiError, classify, parseDetails, parseApiError } from "@/lib/api/errors";
import { buildListQuery, parseListResponse } from "@/lib/hooks/list";
import { formErrorKind, toFormState } from "@/lib/hooks/useServerForm";

type Call = { url: string; method: string; headers: Record<string, string> };
let calls: Call[];
let cookie: string;
let respond: (c: Call, n: number) => Response;

function json(status: number, body: unknown): Response {
  return new Response(body === null ? null : JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

beforeEach(() => {
  calls = [];
  cookie = "";
  vi.stubGlobal("document", { get cookie() { return cookie; } });
  vi.stubGlobal("fetch", async (url: string, init: RequestInit = {}) => {
    const call: Call = { url, method: init.method ?? "GET", headers: (init.headers ?? {}) as Record<string, string> };
    calls.push(call);
    if (url.endsWith("/auth/csrf")) {
      cookie = `csrftoken=tok-${calls.filter((c) => c.url.endsWith("/auth/csrf")).length}`;
      return json(200, { detail: "ok" });
    }
    return respond(call, calls.filter((c) => c.url === url).length);
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
  setStepUpHandler(null);
});

describe("CSRF", () => {
  it("перед первым изменяющим запросом клиент получает токен через GET /auth/csrf", async () => {
    respond = () => json(200, { ok: true });
    await apiFetch("/auth/login", { method: "POST", body: { email: "a@b.test", password: "x" } });
    expect(calls.map((c) => `${c.method} ${c.url}`)).toEqual(["GET /api/v1/auth/csrf", "POST /api/v1/auth/login"]);
    expect(calls[1]?.headers["X-CSRFToken"]).toBe("tok-1");
  });
  it("при имеющемся токене и для GET лишнего запроса нет", async () => {
    respond = () => json(200, {});
    await apiFetch("/auth/me");
    cookie = "csrftoken=have";
    await apiFetch("/x", { method: "POST" });
    expect(calls.some((c) => c.url.endsWith("/auth/csrf"))).toBe(false);
    expect(calls[1]?.headers["X-CSRFToken"]).toBe("have");
  });
  it("параллельные запросы делят один вызов", async () => {
    await Promise.all([ensureCsrf(), ensureCsrf(), ensureCsrf()]);
    expect(calls).toHaveLength(1);
  });
  it("устаревший токен: один повтор со свежим токеном и тем же ключом идемпотентности", async () => {
    cookie = "csrftoken=stale";
    respond = (_c, n) => (n === 1 ? json(403, { error: { code: "csrf_failed" } }) : json(200, { ok: 1 }));
    await expect(apiFetch("/pay", { method: "POST", idempotencyKey: "k-1" })).resolves.toEqual({ ok: 1 });
    const posts = calls.filter((c) => c.method === "POST");
    expect(posts.map((c) => c.headers["X-CSRFToken"])).toEqual(["stale", "tok-1"]);
    expect(posts.map((c) => c.headers["Idempotency-Key"])).toEqual(["k-1", "k-1"]);
  });
});

describe("step-up", () => {
  it("после подтверждения исходный запрос повторяется один раз", async () => {
    cookie = "csrftoken=t";
    const handler = vi.fn(async () => true);
    setStepUpHandler(handler);
    respond = (_c, n) => (n === 1 ? json(403, { error: { code: "mfa_step_up_required" } }) : json(200, { done: true }));
    await expect(apiFetch("/sensitive", { method: "POST" })).resolves.toEqual({ done: true });
    expect(handler).toHaveBeenCalledTimes(1);
  });
  it("отказ пользователя или noStepUp — ошибка возвращается вызывающему, повторов нет", async () => {
    cookie = "csrftoken=t";
    const handler = vi.fn(async () => false);
    setStepUpHandler(handler);
    respond = () => json(403, { error: { code: "mfa_step_up_required" } });
    await expect(apiFetch("/sensitive", { method: "POST" })).rejects.toMatchObject({ kind: "step_up_required" });
    await expect(apiFetch("/sensitive", { method: "POST", noStepUp: true })).rejects.toBeInstanceOf(ApiError);
    expect(handler).toHaveBeenCalledTimes(1);
    expect(calls.filter((c) => c.url.endsWith("/sensitive"))).toHaveLength(2);
  });
  it("обычный отказ 403 диалог не открывает", async () => {
    cookie = "csrftoken=t";
    const handler = vi.fn(async () => true);
    setStepUpHandler(handler);
    respond = () => json(403, { error: { code: "permission_denied" } });
    await expect(apiFetch("/x")).rejects.toMatchObject({ kind: "forbidden" });
    expect(handler).not.toHaveBeenCalled();
    expect(classify(403, "mfa_step_up_required")).toBe("step_up_required");
    expect(classify(401, "invalid_mfa_code")).toBe("invalid_code");
  });
});

describe("ошибки полей сервера", () => {
  it("список строк DRF (требования к паролю) становится общей ошибкой формы", () => {
    expect(parseDetails(["Пароль слишком короткий.", "Пароль слишком простой."])).toEqual([{ field: "", code: "", message: "Пароль слишком короткий. Пароль слишком простой." }]);
  });
  it("отказ CSRF распознаётся в обоих видах ответа backend", () => {
    expect(isCsrfFailure(parseApiError(403, null))).toBe(true);
    expect(isCsrfFailure(parseApiError(403, { error: { code: "permission_denied", message: "CSRF Failed: CSRF token missing." } }))).toBe(true);
    expect(isCsrfFailure(parseApiError(403, { error: { code: "permission_denied", message: "Нет доступа" } }))).toBe(false);
    expect(isCsrfFailure(parseApiError(403, { error: { code: "mfa_step_up_required", message: "x" } }))).toBe(false);
  });
  it("словарь DRF превращается в ошибки полей", () => {
    expect(parseDetails({ amount: ["Сумма больше нуля.", "Не более двух знаков."], non_field_errors: ["Общая ошибка."], bad: 5 })).toEqual([
      { field: "amount", code: "", message: "Сумма больше нуля. Не более двух знаков." },
      { field: "", code: "", message: "Общая ошибка." },
    ]);
    expect(parseDetails(null)).toEqual([]);
    expect(parseDetails("x")).toEqual([]);
  });
  it("состояние формы: поля отдельно, общий текст отдельно", () => {
    const withFields = toFormState(parseApiError(400, { error: { code: "validation_error", message: "Ошибка проверки данных", details: { email: ["Неверный адрес."] } } }));
    expect(withFields).toEqual({ fieldErrors: { email: "Неверный адрес." }, formError: null });
    const general = toFormState(parseApiError(422, { error: { code: "insufficient_funds", message: "Недостаточно средств", details: null, request_id: "r-9" } }));
    expect(general).toEqual({ fieldErrors: {}, formError: { kind: "invalid", message: "Недостаточно средств", requestId: "r-9" } });
    expect(toFormState(new Error("x")).formError?.kind).toBe("unknown");
    expect(formErrorKind(parseApiError(409, null))).toBe("conflict");
    expect(formErrorKind(parseApiError(429, null))).toBe("rate_limited");
  });
});

describe("список", () => {
  it("разбирает курсорный ответ и не падает на чужом теле", () => {
    expect(parseListResponse({ results: [{ id: 1 }], next_cursor: "n", prev_cursor: null, has_more: true })).toEqual({ rows: [{ id: 1 }], nextCursor: "n", prevCursor: null });
    for (const body of [null, "x", 5, {}, { results: "no" }]) expect(parseListResponse(body).rows).toEqual([]);
    expect(parseListResponse([{ id: 2 }]).rows).toEqual([{ id: 2 }]);
  });
  it("строка запроса: пустые фильтры не отправляются", () => {
    expect(buildListQuery({ q: " касса ", status: "", from: "2027-01-01" }, 50, null)).toBe("q=%D0%BA%D0%B0%D1%81%D1%81%D0%B0&from=2027-01-01&limit=50");
    expect(buildListQuery({}, 20, "abc")).toBe("limit=20&cursor=abc");
  });
});

describe("имя файла экспорта", () => {
  it("берётся из Content-Disposition; небезопасное имя заменяется запасным", async () => {
    const { fileNameFrom } = await import("@/lib/api/client");
    expect(fileNameFrom('attachment; filename="pnl_2027-01-01_2027-01-31.pdf"', "x.pdf")).toBe("pnl_2027-01-01_2027-01-31.pdf");
    expect(fileNameFrom("attachment; filename=cash-flow.xlsx", "x.xlsx")).toBe("cash-flow.xlsx");
    expect(fileNameFrom('attachment; filename="../../etc/passwd"', "report.pdf")).toBe("report.pdf");
    expect(fileNameFrom(null, "report.xlsx")).toBe("report.xlsx");
  });
});
