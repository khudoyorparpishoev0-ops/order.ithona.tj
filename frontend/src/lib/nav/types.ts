export const ROLES = ["CEO", "CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER"] as const;
export type Role = (typeof ROLES)[number];
export const LOCALES = ["ru", "en", "tg"] as const;
export type Locale = (typeof LOCALES)[number];
export const DEFAULT_LOCALE: Locale = "ru";
export type Wave = "T1" | "T2" | "T3";

export interface PageDef {
  id: string;
  route: string;
  title: Record<Locale, string>;
  roles: readonly string[];
  wave: string;
  anonymous: boolean;
}

export function isRole(value: unknown): value is Role {
  return typeof value === "string" && (ROLES as readonly string[]).includes(value);
}
export function isLocale(value: unknown): value is Locale {
  return typeof value === "string" && (LOCALES as readonly string[]).includes(value);
}
