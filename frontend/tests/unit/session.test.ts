import { describe, expect, it } from "vitest";
import { parseMe, pendingPath } from "@/lib/api/server";

// Тело — фактический ответ GET /auth/me (backend/apps/identity/api/views.py: MeView).
const user = { id: "0190-1", email: "a@example.test", full_name: "А", role: "CASHIER", language: "tg", requires_credential_change: false };

describe("parseMe", () => {
  it("полноценная сессия", () => {
    expect(parseMe({ user, full_session: true, mfa_enrolled: true, mfa_fresh: false })).toEqual({ status: "ok", me: { id: "0190-1", email: "a@example.test", fullName: "А", role: "CASHIER", language: "tg" } });
  });
  it("пароль принят, второй фактор не пройден: различает привязанное и непривязанное устройство", () => {
    expect(parseMe({ user, full_session: false, mfa_enrolled: true })).toEqual({ status: "two_factor_required", enrolled: true });
    expect(parseMe({ user, full_session: false, mfa_enrolled: false })).toEqual({ status: "two_factor_required", enrolled: false });
    expect(parseMe({ user })).toEqual({ status: "two_factor_required", enrolled: false });
  });
  it("временный пароль важнее всего остального", () => {
    expect(parseMe({ user: { ...user, requires_credential_change: true }, full_session: true, mfa_enrolled: true })).toEqual({ status: "password_change_required" });
  });
  it("неизвестная роль или мусор — сессии нет", () => {
    expect(parseMe({ user: { ...user, role: "ADMIN" }, full_session: true })).toEqual({ status: "unauthenticated" });
    expect(parseMe(null)).toEqual({ status: "unauthenticated" });
    expect(parseMe({ id: "x", role: "CEO" })).toEqual({ status: "unauthenticated" });
  });
});

describe("pendingPath", () => {
  it("ведёт на нужный шаг входа", () => {
    expect(pendingPath({ status: "unauthenticated" })).toBe("/login");
    expect(pendingPath({ status: "password_change_required" })).toBe("/login/change-password");
    expect(pendingPath({ status: "two_factor_required", enrolled: true })).toBe("/login/2fa");
    expect(pendingPath({ status: "two_factor_required", enrolled: false })).toBe("/setup-2fa");
    expect(pendingPath({ status: "unavailable" })).toBeNull();
  });
});
