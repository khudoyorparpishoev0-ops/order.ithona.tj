import { describe, expect, it } from "vitest";
import { businessToday } from "@/lib/format";
import { isValidPeriod, periodFor } from "@/lib/period";

describe("периоды отчётов — календарные дни Asia/Dushanbe", () => {
  it("день, неделя (пн–вс), месяц, квартал, год", () => {
    expect(periodFor("day", "2027-01-13")).toEqual({ date_from: "2027-01-13", date_to: "2027-01-13" });
    expect(periodFor("week", "2027-01-13")).toEqual({ date_from: "2027-01-11", date_to: "2027-01-17" });
    expect(periodFor("month", "2027-02-10")).toEqual({ date_from: "2027-02-01", date_to: "2027-02-28" });
    expect(periodFor("quarter", "2027-05-31")).toEqual({ date_from: "2027-04-01", date_to: "2027-06-30" });
    expect(periodFor("year", "2027-05-31")).toEqual({ date_from: "2027-01-01", date_to: "2027-12-31" });
  });
  it("границы: воскресенье и понедельник, неделя через границу года, високосный февраль", () => {
    expect(periodFor("week", "2027-01-17")).toEqual({ date_from: "2027-01-11", date_to: "2027-01-17" });
    expect(periodFor("week", "2027-01-18").date_from).toBe("2027-01-18");
    expect(periodFor("week", "2027-01-01")).toEqual({ date_from: "2026-12-28", date_to: "2027-01-03" });
    expect(periodFor("month", "2028-02-15").date_to).toBe("2028-02-29");
    expect(periodFor("quarter", "2027-12-31")).toEqual({ date_from: "2027-10-01", date_to: "2027-12-31" });
  });
  it("день берётся по времени Душанбе, а не по UTC и не по часовому поясу браузера", () => {
    // 31.12.2026 20:30 UTC — в Душанбе уже 01.01.2027 01:30.
    const today = businessToday(new Date("2026-12-31T20:30:00Z"));
    expect(today).toBe("2027-01-01");
    expect(periodFor("year", today).date_from).toBe("2027-01-01");
    expect(periodFor("month", today)).toEqual({ date_from: "2027-01-01", date_to: "2027-01-31" });
  });
  it("некорректная дата — ошибка; произвольный период проверяется", () => {
    expect(() => periodFor("month", "2027-02-30")).toThrow(TypeError);
    expect(() => periodFor("month", "13.01.2027")).toThrow(TypeError);
    expect(isValidPeriod({ date_from: "2027-01-01", date_to: "2027-01-01" })).toBe(true);
    expect(isValidPeriod({ date_from: "2027-02-01", date_to: "2027-01-01" })).toBe(false);
    expect(isValidPeriod({ date_from: "", date_to: "2027-01-01" })).toBe(false);
  });
});
