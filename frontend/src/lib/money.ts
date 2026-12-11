import type { Locale } from "@/lib/nav/types";

// Денежные значения приходят с сервера строками Decimal ("1234567.89").
// Форматирование — только строковые операции: Number/parseFloat здесь запрещены,
// чтобы большие суммы и копейки не искажались двоичной арифметикой.

const DECIMAL_RE = /^-?\d+(\.\d+)?$/;
const NBSP = " ";
const MINUS = "−";

const SEPARATORS: Record<Locale, { group: string; decimal: string }> = {
  ru: { group: NBSP, decimal: "," },
  tg: { group: NBSP, decimal: "," },
  en: { group: ",", decimal: "." },
};

export const HIDDEN_AMOUNT = "•••";

export function isDecimalString(value: unknown): value is string {
  return typeof value === "string" && DECIMAL_RE.test(value);
}

export type MoneySign = "negative" | "zero" | "positive";

export function moneySign(value: string): MoneySign {
  if (!isDecimalString(value)) throw new TypeError(`Not a decimal string: ${String(value)}`);
  if (/^-?0+(\.0+)?$/.test(value)) return "zero";
  return value.startsWith("-") ? "negative" : "positive";
}

/** Формат суммы с ровно двумя знаками. Третий и далее знаки не округляются, а считаются ошибкой данных. */
export function formatAmount(value: string, locale: Locale): string {
  if (!isDecimalString(value)) throw new TypeError(`Not a decimal string: ${String(value)}`);
  const negative = value.startsWith("-");
  const [intRaw = "0", fracRaw = ""] = (negative ? value.slice(1) : value).split(".");
  if (fracRaw.length > 2 && /[1-9]/.test(fracRaw.slice(2))) {
    throw new RangeError(`Money value has more than 2 decimal places: ${value}`);
  }
  const frac = (fracRaw + "00").slice(0, 2);
  const int = intRaw.replace(/^0+(?=\d)/, "");
  const { group, decimal } = SEPARATORS[locale];
  const grouped = int.replace(/\B(?=(\d{3})+(?!\d))/g, group);
  const isZero = /^0+$/.test(int) && frac === "00";
  return `${negative && !isZero ? MINUS : ""}${grouped}${decimal}${frac}`;
}

export function formatMoney(value: string, currency: string, locale: Locale, opts: { hidden?: boolean } = {}): string {
  if (opts.hidden) return `${HIDDEN_AMOUNT}${NBSP}${currency}`;
  return `${formatAmount(value, locale)}${NBSP}${currency}`;
}

/** Проверка ввода суммы в форме: возвращает каноническую строку Decimal или null. */
export function parseAmountInput(input: string): string | null {
  const cleaned = input.replace(/[\s ]/g, "").replace(",", ".");
  if (!/^\d+(\.\d{1,2})?$/.test(cleaned)) return null;
  const [int = "0", frac = ""] = cleaned.split(".");
  return `${int.replace(/^0+(?=\d)/, "")}.${(frac + "00").slice(0, 2)}`;
}

/** Сумма в минимальных единицах (копейках) как BigInt — для сравнения и разности без двоичной арифметики. */
export function toCents(value: string): bigint {
  if (!isDecimalString(value)) throw new TypeError(`Not a decimal string: ${String(value)}`);
  const negative = value.startsWith("-");
  const [int = "0", frac = ""] = (negative ? value.slice(1) : value).split(".");
  if (frac.length > 2 && /[1-9]/.test(frac.slice(2))) throw new RangeError(`Money value has more than 2 decimal places: ${value}`);
  const cents = BigInt(int) * 100n + BigInt((frac + "00").slice(0, 2));
  return negative ? -cents : cents;
}

/** Обратное преобразование: копейки → строка Decimal с двумя знаками. */
export function fromCents(cents: bigint): string {
  const negative = cents < 0n;
  const abs = negative ? -cents : cents;
  return `${negative ? "-" : ""}${abs / 100n}.${(abs % 100n).toString().padStart(2, "0")}`;
}

/** Разность двух сумм строкой Decimal (a − b). */
export function subtractMoney(a: string, b: string): string {
  return fromCents(toCents(a) - toCents(b));
}

/**
 * Стоимость позиции: количество (до 4 знаков) × цена (до 2 знаков), округление до копеек «половина вверх»,
 * как на сервере (ROUND_HALF_UP). Целочисленная арифметика, без чисел с плавающей точкой. null — ввод неверен.
 */
export function lineTotal(quantity: string, price: string): string | null {
  const q = quantity.replace(/[\s ]/g, "").replace(",", ".");
  const p = parseAmountInput(price);
  if (!/^\d+(\.\d{1,4})?$/.test(q) || p === null) return null;
  const [int = "0", frac = ""] = q.split(".");
  const qty = BigInt(int) * 10000n + BigInt((frac + "0000").slice(0, 4));
  return fromCents((qty * toCents(p) + 5000n) / 10000n);
}

/** Сумма нескольких сумм строкой Decimal. */
export function sumMoney(values: readonly string[]): string {
  return fromCents(values.reduce((acc, v) => acc + toCents(v), 0n));
}
