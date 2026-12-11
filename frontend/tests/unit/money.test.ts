import { describe, expect, it } from "vitest";
import { HIDDEN_AMOUNT, formatAmount, formatMoney, isDecimalString, moneySign, parseAmountInput } from "@/lib/money";
import { fromCents, subtractMoney, toCents } from "@/lib/money";
import { businessToday } from "@/lib/format";

const NBSP = " ";
const MINUS = "−";

describe("formatAmount", () => {
  it("ru: пробел между разрядами и запятая", () => {
    expect(formatAmount("1234567.5", "ru")).toBe(`1${NBSP}234${NBSP}567,50`);
    expect(formatAmount("0", "ru")).toBe("0,00");
    expect(formatAmount("999.99", "ru")).toBe("999,99");
  });
  it("tg: как ru", () => {
    expect(formatAmount("30000.00", "tg")).toBe(`30${NBSP}000,00`);
  });
  it("en: запятая между разрядами и точка", () => {
    expect(formatAmount("1234567.5", "en")).toBe("1,234,567.50");
  });
  it("отрицательные суммы — с типографским минусом", () => {
    expect(formatAmount("-850.00", "ru")).toBe(`${MINUS}850,00`);
    expect(formatAmount("-1000", "en")).toBe(`${MINUS}1,000.00`);
  });
  it("не теряет точность на суммах больше 2^53", () => {
    expect(formatAmount("12345678901234567890.12", "en")).toBe("12,345,678,901,234,567,890.12");
    expect(formatAmount("9007199254740993.01", "ru")).toBe(`9${NBSP}007${NBSP}199${NBSP}254${NBSP}740${NBSP}993,01`);
  });
  it("классический пример ошибки float: 0.1 + 0.2 не участвует — строка выводится как есть", () => {
    expect(formatAmount("0.30", "en")).toBe("0.30");
  });
  it("отклоняет не-Decimal и лишние знаки", () => {
    for (const bad of ["1e3", "abc", "", "1,5", "1.", ".5", "NaN", "1.005"]) expect(() => formatAmount(bad, "ru"), bad).toThrow();
  });
  it("допускает незначащие нули после двух знаков", () => {
    expect(formatAmount("10.5000", "en")).toBe("10.50");
  });
});

describe("formatMoney", () => {
  it("добавляет код валюты", () => {
    expect(formatMoney("100", "TJS", "ru")).toBe(`100,00${NBSP}TJS`);
    expect(formatMoney("100", "USD", "en")).toBe(`100.00${NBSP}USD`);
  });
  it("режим «скрыть суммы» не выводит ни одной цифры", () => {
    const out = formatMoney("123456.78", "TJS", "ru", { hidden: true });
    expect(out).toContain(HIDDEN_AMOUNT);
    expect(out).not.toMatch(/\d/);
  });
});

describe("вспомогательные функции", () => {
  it("isDecimalString", () => {
    expect(isDecimalString("12.30")).toBe(true);
    expect(isDecimalString("-0.01")).toBe(true);
    expect(isDecimalString(12.3)).toBe(false);
    expect(isDecimalString("12,30")).toBe(false);
  });
  it("moneySign", () => {
    expect(moneySign("-0.01")).toBe("negative");
    expect(moneySign("0.00")).toBe("zero");
    expect(moneySign("-0.00")).toBe("zero");
    expect(moneySign("5")).toBe("positive");
  });
  it("parseAmountInput принимает запятую и пробелы, возвращает строку Decimal", () => {
    expect(parseAmountInput("1 234,5")).toBe("1234.50");
    expect(parseAmountInput("1234.56")).toBe("1234.56");
    expect(parseAmountInput("12.345")).toBeNull();
    expect(parseAmountInput("abc")).toBeNull();
    expect(parseAmountInput("")).toBeNull();
  });
});

describe("копейки целыми числами", () => {
  it("строка Decimal ↔ копейки без потери точности на больших суммах", () => {
    expect(toCents("123456789012345678.99")).toBe(12345678901234567899n);
    expect(fromCents(12345678901234567899n)).toBe("123456789012345678.99");
    expect(toCents("-0.05")).toBe(-5n);
    expect(fromCents(-5n)).toBe("-0.05");
    expect(toCents("7")).toBe(700n);
    expect(toCents("7.5")).toBe(750n);
  });
  it("разность считается точно там, где двоичная арифметика ошибается", () => {
    expect(subtractMoney("0.30", "0.10")).toBe("0.20");
    expect(subtractMoney("990.50", "1000.00")).toBe("-9.50");
    expect(subtractMoney("1000.00", "1000.00")).toBe("0.00");
  });
  it("третий значащий знак и не-числа отвергаются", () => {
    expect(() => toCents("1.005")).toThrow(RangeError);
    expect(() => toCents("1,5")).toThrow(TypeError);
    expect(toCents("1.500")).toBe(150n);
  });
  it("день учёта режется по времени Душанбе", () => {
    expect(businessToday(new Date("2027-01-01T19:30:00Z"))).toBe("2027-01-02");
    expect(businessToday(new Date("2027-01-01T18:59:00Z"))).toBe("2027-01-01");
  });
});

import { lineTotal, sumMoney } from "@/lib/money";
import { mustChangePassword } from "@/lib/api/me";

describe("стоимость позиции заявки", () => {
  it("считается целыми числами, без двоичной погрешности", () => {
    expect(lineTotal("3", "0.10")).toBe("0.30");
    expect(lineTotal("1,5", "850,01")).toBe("1275.02");
    expect(lineTotal("0.0001", "100.00")).toBe("0.01");
    expect(lineTotal("100", "950")).toBe("95000.00");
    expect(lineTotal("123456789.1234", "99999999.99")).toBe("12345678911105432.11");
  });
  it("округляет половину вверх, как сервер", () => {
    expect(lineTotal("0.5", "0.01")).toBe("0.01");
    expect(lineTotal("0.4999", "0.01")).toBe("0.00");
  });
  it("отклоняет неверный ввод", () => {
    for (const [q, p] of [["", "1"], ["1", ""], ["1.23456", "1"], ["-1", "1"], ["1", "1.234"], ["1e3", "1"]] as const) expect(lineTotal(q, p)).toBeNull();
  });
  it("сумма позиций", () => {
    expect(sumMoney(["0.10", "0.20"])).toBe("0.30");
    expect(sumMoney([])).toBe("0.00");
  });
});

describe("признак временного пароля читается в одном месте", () => {
  it("понимает текущее и возможное новое имя поля", () => {
    expect(mustChangePassword({ requires_credential_change: true })).toBe(true);
    expect(mustChangePassword({ credential_change_required: true })).toBe(true);
    expect(mustChangePassword({ must_change_password: false })).toBe(false);
    expect(mustChangePassword({ must_change_password: "true" })).toBe(false);
    expect(mustChangePassword(null)).toBe(false);
  });
});
