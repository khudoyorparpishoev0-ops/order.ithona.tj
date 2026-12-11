import "server-only";
import { mustChangePassword } from "./me";
import { cookies } from "next/headers";
import { isLocale, isRole, type Locale, type Role } from "@/lib/nav/types";

const API_BASE = process.env.API_BASE_URL ?? "http://127.0.0.1:8000";

export interface Me {
  id: string;
  email: string;
  fullName: string;
  role: Role;
  language: Locale | null;
}

/**
 * Состояние сессии по фактическому ответу GET /auth/me (backend/apps/identity/api/views.py):
 * {"user": {id, email, full_name, role, language, requires_credential_change}, "full_session", "mfa_enrolled", "mfa_fresh"}.
 * Без сессии backend отвечает 403 not_authenticated.
 */
export type MeResult =
  | { status: "ok"; me: Me }
  | { status: "unauthenticated" }
  /** Пароль принят, но он временный: до смены пароля приложение закрыто. */
  | { status: "password_change_required" }
  /** Пароль принят, второй фактор не пройден; enrolled=false — устройство ещё не привязано. */
  | { status: "two_factor_required"; enrolled: boolean }
  | { status: "unavailable" };

/** Разбор тела /auth/me. Чистая функция — покрыта unit-тестами. Тело недоверенное. */
export function parseMe(raw: unknown): MeResult {
  if (typeof raw !== "object" || raw === null) return { status: "unauthenticated" };
  const r = raw as Record<string, unknown>;
  const u = typeof r.user === "object" && r.user !== null ? (r.user as Record<string, unknown>) : null;
  // Неизвестная роль трактуется как отсутствие сессии.
  if (!u || !isRole(u.role) || typeof u.id !== "string") return { status: "unauthenticated" };
  if (mustChangePassword(u)) return { status: "password_change_required" };
  if (r.full_session !== true) return { status: "two_factor_required", enrolled: r.mfa_enrolled === true };
  return {
    status: "ok",
    me: {
      id: u.id,
      email: typeof u.email === "string" ? u.email : "",
      fullName: typeof u.full_name === "string" ? u.full_name : "",
      role: u.role,
      language: isLocale(u.language) ? u.language : null,
    },
  };
}

/** Куда вести пользователя с незавершённым входом; null — сессия полноценная. */
export function pendingPath(session: MeResult): string | null {
  switch (session.status) {
    case "unauthenticated": return "/login";
    case "password_change_required": return "/login/change-password";
    case "two_factor_required": return session.enrolled ? "/login/2fa" : "/setup-2fa";
    default: return null;
  }
}

/** Профиль текущего пользователя — источник роли для серверной защиты маршрутов. */
export async function getMe(): Promise<MeResult> {
  const jar = await cookies();
  const cookieHeader = jar.getAll().map((c) => `${c.name}=${encodeURIComponent(c.value)}`).join("; ");
  let res: Response;
  try {
    res = await fetch(`${API_BASE}/api/v1/auth/me`, { headers: { Cookie: cookieHeader, Accept: "application/json" }, cache: "no-store" });
  } catch {
    return { status: "unavailable" };
  }
  if (res.status === 401 || res.status === 403) return { status: "unauthenticated" };
  if (!res.ok) return { status: "unavailable" };
  return parseMe(await res.json().catch(() => null));
}
