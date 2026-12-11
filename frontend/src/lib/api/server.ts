import "server-only";
import { cookies } from "next/headers";
import { isLocale, isRole, type Locale, type Role } from "@/lib/nav/types";

const API_BASE = process.env.API_BASE_URL ?? "http://127.0.0.1:8000";

export interface Me {
  id: string;
  fullName: string;
  role: Role;
  permissions: string[];
  language: Locale | null;
  twoFactorEnabled: boolean;
  companyName: string;
}

export type MeResult = { status: "ok"; me: Me } | { status: "unauthenticated" } | { status: "two_factor_required" } | { status: "unavailable" };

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
  if (res.status === 401 || res.status === 403) {
    const body: unknown = await res.json().catch(() => null);
    const code = typeof body === "object" && body !== null && "error" in body ? (body as { error?: { code?: string } }).error?.code : undefined;
    return { status: code === "two_factor_required" ? "two_factor_required" : "unauthenticated" };
  }
  if (!res.ok) return { status: "unavailable" };
  const raw = (await res.json().catch(() => null)) as Record<string, unknown> | null;
  // Фактический ответ backend: {"user": {...}, "full_session": bool}. Плоский вид оставлен для совместимости.
  const nested = raw && typeof raw.user === "object" && raw.user !== null;
  const b = nested ? (raw.user as Record<string, unknown>) : raw;
  // Пароль принят, второй фактор не пройден: приложение недоступно.
  if (nested && raw.full_session !== true) return { status: "two_factor_required" };
  // Ответ backend проверяется: неизвестная роль трактуется как отсутствие сессии.
  if (!b || !isRole(b.role) || typeof b.id !== "string") return { status: "unauthenticated" };
  return {
    status: "ok",
    me: {
      id: b.id,
      fullName: typeof b.full_name === "string" ? b.full_name : "",
      role: b.role,
      permissions: Array.isArray(b.permissions) ? b.permissions.filter((p): p is string => typeof p === "string") : [],
      language: isLocale(b.language) ? b.language : null,
      twoFactorEnabled: b.two_factor_enabled === true,
      companyName: typeof b.company === "object" && b.company !== null && typeof (b.company as { name?: unknown }).name === "string" ? (b.company as { name: string }).name : "",
    },
  };
}
