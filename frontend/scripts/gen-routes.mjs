// Порождает src/lib/nav/routes.generated.ts из docs/UI_PAGE_MAP.md (единственный источник перечня страниц).
import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const md = readFileSync(resolve(root, "../docs/UI_PAGE_MAP.md"), "utf8").split("\n");
const CODES = { CEO: "CEO", CSH: "CASHIER", ACC: "ACCOUNTANT", ENG: "CHIEF_ENGINEER", REQ: "REQUESTER" };
const ALL = Object.values(CODES);
let header = [];
const pages = [];
for (const line of md) {
  if (line.startsWith("| ID |")) header = line.trim().replace(/^\||\|$/g, "").split("|").map((x) => x.trim());
  if (!line.startsWith("| P-")) continue;
  const c = line.trim().replace(/^\||\|$/g, "").split("|").map((x) => x.trim());
  const id = c[0];
  const route = c[1].replace(/`/g, "");
  const [ru, en, tg] = c[2].split(" / ").map((x) => x.trim());
  const rolesIdx = header.indexOf("Роли");
  const rolesText = rolesIdx >= 0 ? c[rolesIdx] : "CEO";
  let roles;
  if (/аноним/.test(rolesText)) roles = [];
  else if (/^все/.test(rolesText) || /по правам/.test(rolesText)) roles = ALL;
  else {
    roles = Object.entries(CODES).filter(([k]) => rolesText.includes(k)).map(([, r]) => r);
    if (/автор|ответственный/.test(rolesText)) roles = [...new Set([...roles, "CASHIER", "ACCOUNTANT"])];
    if (roles.length === 0) roles = ["CEO"];
  }
  const wave = (c[c.length - 2].match(/T\d/) ?? ["T1"])[0];
  pages.push({ id, route, title: { ru, en: en ?? ru, tg: tg ?? ru }, roles, wave, anonymous: /аноним/.test(rolesText) });
}
const out = `// СГЕНЕРИРОВАНО scripts/gen-routes.mjs из docs/UI_PAGE_MAP.md — не править вручную.
// Таблица нужна только для навигации и раннего отказа; окончательную проверку прав всегда выполняет backend.
import type { PageDef } from "./types";

export const PAGES: readonly PageDef[] = ${JSON.stringify(pages, null, 2)};
`;
writeFileSync(resolve(root, "src/lib/nav/routes.generated.ts"), out);
const by = (w) => pages.filter((p) => p.wave === w).length;
console.log(`pages: ${pages.length} (T1 ${by("T1")}, T2 ${by("T2")}, T3 ${by("T3")})`);
