import { existsSync, readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const ROOT = join(__dirname, "..", "..");
const BUILD = join(ROOT, ".next");
const MARKER = "MOCK-API-DEV-ONLY";

function* walk(dir: string): Generator<string> {
  for (const name of readdirSync(dir)) {
    if (name === "cache") continue;
    const full = join(dir, name);
    if (statSync(full).isDirectory()) yield* walk(full);
    else yield full;
  }
}

describe("mock-слой не попадает в сборку", () => {
  it("маркер действительно стоит в mock-сервере", () => {
    expect(readFileSync(join(ROOT, "mock", "server.mjs"), "utf8")).toContain(MARKER);
  });
  it("исходники приложения не импортируют mock", () => {
    for (const file of walk(join(ROOT, "src"))) expect(readFileSync(file, "utf8"), file).not.toMatch(/mock\/server|MOCK-API-DEV-ONLY|demo-password/);
  });
  // Проверка сборки выполняется, когда .next существует (после npm run build).
  it.skipIf(!existsSync(join(BUILD, "BUILD_ID")))("в .next нет маркера mock, демо-пароля и названий закрытых разделов в клиентских файлах", () => {
    let checked = 0;
    for (const file of walk(BUILD)) {
      if (!/\.(js|html|json|rsc|txt)$/.test(file)) continue;
      const text = readFileSync(file, "utf8");
      checked += 1;
      expect(text.includes(MARKER), file).toBe(false);
      expect(text.includes("demo-password"), file).toBe(false);
      // Клиентские файлы отдаются любому посетителю: названий конфиденциальных разделов в них быть не должно.
      if (file.includes(join(".next", "static"))) expect(/home-cash|ceo-cash|Домашняя касса|Деньги у генерального|HOME_CASH|CEO_ON_HAND|Cash held by the CEO|Хазинаи хонагӣ/.test(text), file).toBe(false);
    }
    expect(checked).toBeGreaterThan(0);
  });
  it.skipIf(!existsSync(join(BUILD, "BUILD_ID")))("в клиентской сборке нет исходных карт (.map) — STAGING не раскрывает исходники", () => {
    const maps = [...walk(join(BUILD, "static"))].filter((f) => f.endsWith(".map"));
    expect(maps).toEqual([]);
  });
});
