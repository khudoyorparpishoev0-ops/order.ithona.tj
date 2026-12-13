// Финансовые данные берутся только с сервера (CONCEPT_A_INTEGRATION_PLAN.md §1, правило 3).
// Проверка дублирует правило ESLint: она срабатывает, даже если правило отключено комментарием в файле.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const SRC = join(__dirname, "..", "..", "src");
const FORBIDDEN = /\b(localStorage|sessionStorage|indexedDB)\b/;

function files(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) return files(p);
    return /\.(ts|tsx|js|jsx|mjs)$/.test(name) ? [p] : [];
  });
}

describe("браузерные хранилища не используются", () => {
  it("в src нет localStorage, sessionStorage и indexedDB", () => {
    const hits = files(SRC).flatMap((f) =>
      readFileSync(f, "utf8")
        .split("\n")
        .map((line, i) => ({ f, i: i + 1, line }))
        .filter(({ line }) => FORBIDDEN.test(line) && !/^\s*(\/\/|\*)/.test(line)),
    );
    expect(hits.map(({ f, i }) => `${f.replace(SRC, "src")}:${i}`)).toEqual([]);
  });

  it("правило ESLint на месте", () => {
    const cfg = JSON.parse(readFileSync(join(__dirname, "..", "..", ".eslintrc.json"), "utf8"));
    const names = (cfg.rules["no-restricted-globals"] as unknown[]).slice(1).map((r) => (r as { name: string }).name);
    expect(names).toEqual(expect.arrayContaining(["localStorage", "sessionStorage", "indexedDB"]));
  });
});
