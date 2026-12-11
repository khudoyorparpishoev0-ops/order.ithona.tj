import { describe, expect, it } from "vitest";
import { buildHeaders, readCookie } from "@/lib/api/client";
import { ApiError, classify, networkError, parseApiError } from "@/lib/api/errors";

describe("parseApiError", () => {
  it("разбирает единый формат ошибки", () => {
    const e = parseApiError(400, { error: { code: "validation_error", message: "Проверьте поля", details: [{ field: "amount", code: "min", message: "Сумма больше нуля" }], request_id: "req-1" } });
    expect(e).toBeInstanceOf(ApiError);
    expect(e.kind).toBe("validation");
    expect(e.code).toBe("validation_error");
    expect(e.requestId).toBe("req-1");
    expect(e.fieldErrors()).toEqual({ amount: "Сумма больше нуля" });
  });
  it("не падает на пустом и чужом теле", () => {
    for (const body of [null, undefined, "<html>", 42, {}, { error: "x" }, { error: { details: "x" } }]) {
      const e = parseApiError(500, body);
      expect(e.code).toBe("http_500");
      expect(e.details).toEqual([]);
    }
  });
  it("берёт request id и Retry-After из заголовков", () => {
    const headers = new Headers({ "x-request-id": "abc", "retry-after": "30" });
    const e = parseApiError(429, null, headers);
    expect(e.kind).toBe("rate_limited");
    expect(e.requestId).toBe("abc");
    expect(e.retryAfterSeconds).toBe(30);
  });
});

describe("classify", () => {
  it("различает виды отказов", () => {
    expect(classify(401, "not_authenticated")).toBe("unauthenticated");
    expect(classify(403, "not_authenticated")).toBe("unauthenticated");
    expect(classify(401, "invalid_credentials")).toBe("invalid_credentials");
    expect(classify(403, "mfa_step_up_required")).toBe("step_up_required");
    expect(classify(403, "recovery_cooldown")).toBe("forbidden");
    expect(classify(429, "too_many_attempts")).toBe("rate_limited");
    expect(classify(403, "forbidden")).toBe("forbidden");
    expect(classify(404, "not_found")).toBe("not_found");
    expect(classify(409, "version_conflict")).toBe("conflict");
    expect(classify(422, "period_closed")).toBe("business_rule");
    expect(classify(503, "x")).toBe("unavailable");
    expect(classify(418, "x")).toBe("unknown");
    expect(networkError().kind).toBe("network");
  });
});

describe("buildHeaders", () => {
  it("GET не несёт CSRF и ключ идемпотентности", () => {
    const h = buildHeaders({ idempotencyKey: "k" }, "token");
    expect(h["X-CSRFToken"]).toBeUndefined();
    expect(h["Idempotency-Key"]).toBeUndefined();
  });
  it("POST несёт CSRF, Idempotency-Key, If-Match и язык", () => {
    const h = buildHeaders({ method: "POST", body: {}, idempotencyKey: "k-1", ifMatch: 7, locale: "tg" }, "token");
    expect(h).toMatchObject({ "X-CSRFToken": "token", "Idempotency-Key": "k-1", "If-Match": '"7"', "Accept-Language": "tg", "Content-Type": "application/json" });
  });
});

describe("readCookie", () => {
  it("находит значение по точному имени", () => {
    expect(readCookie("csrftoken", "a=1; csrftoken=abc%3D; xcsrftoken=zzz")).toBe("abc=");
    expect(readCookie("missing", "a=1")).toBeNull();
  });
});
