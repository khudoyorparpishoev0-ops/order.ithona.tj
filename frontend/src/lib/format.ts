import type { Locale } from "@/lib/nav/types";

export const TIME_ZONE = "Asia/Dushanbe";

// В Intl нет надёжных данных для tg во всех средах; формат дат для tg совпадает с ru (дд.мм.гггг).
const INTL_LOCALE: Record<Locale, string> = { ru: "ru-RU", tg: "ru-RU", en: "en-GB" };

export function formatDate(iso: string, locale: Locale): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) throw new TypeError(`Invalid date: ${iso}`);
  return new Intl.DateTimeFormat(INTL_LOCALE[locale], { timeZone: TIME_ZONE, day: "2-digit", month: "2-digit", year: "numeric" }).format(d);
}

export function formatDateTime(iso: string, locale: Locale): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) throw new TypeError(`Invalid date: ${iso}`);
  return new Intl.DateTimeFormat(INTL_LOCALE[locale], {
    timeZone: TIME_ZONE, day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit", hour12: false,
  }).format(d);
}

/** Сегодняшняя дата учёта (день «режется» по времени Душанбе) в виде ГГГГ-ММ-ДД. */
export function businessToday(now: Date = new Date()): string {
  const parts = new Intl.DateTimeFormat("en-CA", { timeZone: TIME_ZONE, year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(now);
  const get = (type: string) => parts.find((p) => p.type === type)?.value ?? "";
  return `${get("year")}-${get("month")}-${get("day")}`;
}
