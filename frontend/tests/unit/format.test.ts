import { describe, expect, it } from "vitest";
import { formatDate, formatDateTime } from "@/lib/format";

describe("даты в часовом поясе Asia/Dushanbe", () => {
  // 31.12.2026 20:30 UTC — в Душанбе (UTC+5) уже 01.01.2027 01:30.
  const iso = "2026-12-31T20:30:00Z";
  it("ru и tg: дд.мм.гггг", () => {
    expect(formatDate(iso, "ru")).toBe("01.01.2027");
    expect(formatDate(iso, "tg")).toBe("01.01.2027");
  });
  it("en: дд/мм/гггг", () => {
    expect(formatDate(iso, "en")).toBe("01/01/2027");
  });
  it("дата и время — 24 часа", () => {
    expect(formatDateTime(iso, "ru")).toBe("01.01.2027, 01:30");
    expect(formatDateTime(iso, "en")).toBe("01/01/2027, 01:30");
  });
  it("некорректная дата — ошибка, а не «Invalid Date» на экране", () => {
    expect(() => formatDate("не дата", "ru")).toThrow();
  });
});
