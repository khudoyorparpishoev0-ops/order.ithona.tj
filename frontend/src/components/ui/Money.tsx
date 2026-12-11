"use client";
import { useLocale } from "next-intl";
import { formatMoney, moneySign } from "@/lib/money";
import { isLocale, DEFAULT_LOCALE } from "@/lib/nav/types";
import { useHideAmounts } from "@/components/shell/HideAmounts";

/** Сумма приходит строкой Decimal от backend и форматируется без преобразования в число. */
export function Money({ value, currency, colored = false }: { value: string; currency: string; colored?: boolean }) {
  const raw = useLocale();
  const locale = isLocale(raw) ? raw : DEFAULT_LOCALE;
  const { hidden } = useHideAmounts();
  const sign = moneySign(value);
  const tone = !colored || hidden ? "" : sign === "negative" ? "text-finance-negative" : sign === "positive" ? "text-finance-positive" : "text-finance-neutral";
  return <span className={`num whitespace-nowrap ${tone}`}>{formatMoney(value, currency, locale, { hidden })}</span>;
}
