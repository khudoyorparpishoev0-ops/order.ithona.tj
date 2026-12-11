import { describe, expect, it } from "vitest";
import ru from "../../messages/ru.json";
import en from "../../messages/en.json";
import tg from "../../messages/tg.json";
import { LOCALES } from "@/lib/nav/types";
import { PAGES } from "@/lib/nav/routes.generated";
import { messagesForRole } from "@/lib/nav/messages";

type Tree = { [k: string]: string | Tree };

function flatten(tree: Tree, prefix = ""): Record<string, string> {
  return Object.entries(tree).reduce<Record<string, string>>((acc, [k, v]) => (typeof v === "string" ? { ...acc, [prefix + k]: v } : { ...acc, ...flatten(v, `${prefix}${k}.`) }), {});
}
const placeholders = (s: string) => [...new Set([...s.matchAll(/\{(\w+)\s*[,}]/g)].map((m) => m[1]))].sort();

const base = flatten(ru as Tree);
const others = { en: flatten(en as Tree), tg: flatten(tg as Tree) };

describe("переводы", () => {
  it("языков ровно три: ru, en, tg", () => {
    expect([...LOCALES]).toEqual(["ru", "en", "tg"]);
  });
  it.each(Object.entries(others))("%s: нет пропущенных и лишних ключей относительно ru", (_name, dict) => {
    expect(Object.keys(base).filter((k) => !(k in dict))).toEqual([]);
    expect(Object.keys(dict).filter((k) => !(k in base))).toEqual([]);
  });
  it.each(Object.entries(others))("%s: нет пустых строк и совпадают подстановки", (_name, dict) => {
    for (const [key, value] of Object.entries(base)) {
      expect(dict[key]?.trim(), key).not.toBe("");
      expect(placeholders(dict[key] ?? ""), key).toEqual(placeholders(value));
    }
  });
  it("у каждой страницы есть название на трёх языках", () => {
    for (const page of PAGES) for (const l of LOCALES) expect(page.title[l]?.trim(), `${page.id} ${l}`).toBeTruthy();
  });
});

describe("словарь по ролям", () => {
  const text = (role: Parameters<typeof messagesForRole>[1]) => JSON.stringify(messagesForRole(ru as Tree, role));
  it("названия разделов директора не попадают в словарь других ролей и страниц входа", () => {
    for (const role of ["CASHIER", "CHIEF_ENGINEER", "REQUESTER", null] as const) {
      for (const closed of ["Проекты", "Заказчики", "Пользователи", "Поставщики", "Контроль бюджетов", "Оплата труда"]) expect(text(role), `${role}: ${closed}`).not.toContain(closed);
    }
  });
  it("бухгалтер получает поставщиков, но не заказчиков и не проекты", () => {
    expect(text("ACCOUNTANT")).toContain("Поставщики");
    for (const closed of ["Заказчики", "Проекты", "Пользователи", "Контроль бюджетов"]) expect(text("ACCOUNTANT")).not.toContain(closed);
  });
  it("директор получает словарь целиком; общие разделы есть у всех", () => {
    expect(messagesForRole(ru as Tree, "CEO")).toEqual(ru);
    expect(text(null)).toContain("Неверный адрес или пароль.");
  });
});
