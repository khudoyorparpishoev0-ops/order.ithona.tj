/**
 * Периоды отчётов — календарные дни учёта (Asia/Dushanbe). Даты — строки ГГГГ-ММ-ДД; арифметика идёт в UTC
 * над уже «порезанной» датой, поэтому часовой пояс браузера на границы периода не влияет.
 */
export const PERIOD_PRESETS = ["day", "week", "month", "quarter", "year", "custom"] as const;
export type PeriodPreset = (typeof PERIOD_PRESETS)[number];
export interface Period { date_from: string; date_to: string }

const ISO = /^\d{4}-\d{2}-\d{2}$/;

function parse(day: string): Date {
  if (!ISO.test(day)) throw new TypeError(`Invalid day: ${day}`);
  const d = new Date(`${day}T00:00:00Z`);
  if (Number.isNaN(d.getTime()) || d.toISOString().slice(0, 10) !== day) throw new TypeError(`Invalid day: ${day}`);
  return d;
}
const iso = (d: Date) => d.toISOString().slice(0, 10);
const utc = (y: number, m: number, d: number) => new Date(Date.UTC(y, m, d));

/** Границы периода, в который попадает день today. Неделя — с понедельника по воскресенье. */
export function periodFor(preset: Exclude<PeriodPreset, "custom">, today: string): Period {
  const d = parse(today);
  const y = d.getUTCFullYear();
  const m = d.getUTCMonth();
  switch (preset) {
    case "day":
      return { date_from: today, date_to: today };
    case "week": {
      const monday = utc(y, m, d.getUTCDate() - ((d.getUTCDay() + 6) % 7));
      return { date_from: iso(monday), date_to: iso(utc(monday.getUTCFullYear(), monday.getUTCMonth(), monday.getUTCDate() + 6)) };
    }
    case "month":
      return { date_from: iso(utc(y, m, 1)), date_to: iso(utc(y, m + 1, 0)) };
    case "quarter": {
      const q = Math.floor(m / 3) * 3;
      return { date_from: iso(utc(y, q, 1)), date_to: iso(utc(y, q + 3, 0)) };
    }
    case "year":
      return { date_from: `${y}-01-01`, date_to: `${y}-12-31` };
  }
}

/** Произвольный период допустим, если обе даты настоящие и начало не позже конца. */
export function isValidPeriod(p: Period): boolean {
  try {
    return parse(p.date_from).getTime() <= parse(p.date_to).getTime();
  } catch {
    return false;
  }
}
