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
  it("тексты уведомлений директора (безопасность, расхождения, очередь решений) есть только в словаре директора", () => {
    for (const dict of [ru, en, tg]) {
      for (const role of ["CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER", null] as const) {
        expect(JSON.stringify(messagesForRole(dict as Tree, role)), `${role}`).not.toMatch(/"notifCeo"|SECURITY_ACCESS_DENIED|CASH_DISCREPANCY|REPORT_EXPORTED/);
      }
      expect(messagesForRole(dict as Tree, "CEO")).toHaveProperty("notifCeo");
      expect(messagesForRole(dict as Tree, "REQUESTER")).toHaveProperty("notif");
      expect(messagesForRole(dict as Tree, "REQUESTER")).not.toHaveProperty("adjNotif");
      expect(messagesForRole(dict as Tree, "CASHIER")).toHaveProperty("adjNotif");
    }
  });
  it("решения директора, поступления заказчиков и статьи бюджета есть только у тех ролей, которым они открыты", () => {
    const ceoOnly = ["Очередь решений", "Будущее финансирование", "Поступления", "Дебиторская задолженность", "Приёмка работ", "Панель директора", "Decision queue", "Receivables", "Қарзи дебиторӣ"];
    for (const dict of [ru, en, tg]) {
      for (const role of ["CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER", null] as const) {
        const out = JSON.stringify(messagesForRole(dict as Tree, role));
        for (const closed of ceoOnly) expect(out, `${role}: ${closed}`).not.toContain(closed);
        expect(out, `${role}`).not.toMatch(/"reqCeo"|"recv"|"dashCeo"|"hist"|"fxReval"|"refCeo"/);
      }
    }
    for (const role of ["CHIEF_ENGINEER", "REQUESTER", null] as const) {
      const out = text(role);
      for (const closed of ["Подотчётные средства", "Зарегистрировать оплату", "Закрыть заявку", "Статья бюджета"]) expect(out, `${role}: ${closed}`).not.toContain(closed);
    }
    expect(text("REQUESTER")).toContain("Новая заявка");
    expect(text("CASHIER")).toContain("Выдача под отчёт");
    expect(text("ACCOUNTANT")).toContain("Мой подотчёт");
  });
  it("бухгалтер получает поставщиков, но не заказчиков и не проекты", () => {
    expect(text("ACCOUNTANT")).toContain("Поставщики");
    for (const closed of ["Заказчики", "Проекты", "Пользователи", "Контроль бюджетов"]) expect(text("ACCOUNTANT")).not.toContain(closed);
  });
  it("названия счетов директора, сводка и резервы есть только в словаре директора — на всех трёх языках", () => {
    const ceoOnly = ["Домашняя касса", "Деньги у генерального директора", "Сводка по валютам", "Резервы", "Начальные остатки", "Home cash", "Cash held by the CEO", "Reservations", "Хазинаи хонагӣ", "Пул дар дасти директори генералӣ"];
    for (const dict of [ru, en, tg]) {
      for (const role of ["CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER", null] as const) {
        const out = JSON.stringify(messagesForRole(dict as Tree, role));
        for (const closed of ceoOnly) expect(out, `${role}: ${closed}`).not.toContain(closed);
        expect(out, `${role}`).not.toMatch(/HOME_CASH|CEO_ON_HAND|moneyCeo/);
      }
    }
  });
  it("денежные разделы: кассир получает передачи и сверку, бухгалтер — передачи без сверки, остальные — ничего", () => {
    expect(text("CASHIER")).toContain("Передачи денег");
    expect(text("CASHIER")).toContain("Сверка кассы");
    expect(text("ACCOUNTANT")).toContain("Передачи денег");
    expect(text("ACCOUNTANT")).not.toContain("Сверка кассы");
    for (const role of ["CHIEF_ENGINEER", "REQUESTER", null] as const) for (const closed of ["Передачи денег", "Сверка кассы", "Обмен валют", "Офисная касса"]) expect(text(role), `${role}: ${closed}`).not.toContain(closed);
  });
  it("контроль и карточки: разделы директора не попадают другим ролям ни в одной локали", () => {
    const ceoOnly = ["adjCeo", "periods", "settings", "cardsCeo"];
    for (const tree of [ru, en, tg] as Tree[]) {
      for (const role of ["CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER", null] as const) {
        const got = messagesForRole(tree, role);
        for (const ns of ceoOnly) expect(got, `${role}: ${ns}`).not.toHaveProperty(ns);
      }
      expect(messagesForRole(tree, "CASHIER")).toHaveProperty("adj");
      expect(messagesForRole(tree, "CASHIER")).not.toHaveProperty("cards");
      expect(messagesForRole(tree, "ACCOUNTANT")).toHaveProperty("adj");
      expect(messagesForRole(tree, "ACCOUNTANT")).toHaveProperty("cards");
      for (const role of ["CHIEF_ENGINEER", "REQUESTER", null] as const) for (const ns of ["adj", "cards"]) expect(messagesForRole(tree, role), `${role}: ${ns}`).not.toHaveProperty(ns);
      for (const ns of ceoOnly) expect(tree, ns).toHaveProperty(ns);
    }
  });
  it("отчёты, главная книга, аудит, копии, кредиторка: разделы и названия отчётов директора закрыты остальным ролям во всех локалях", () => {
    const ceoOnly = ["reportsCeo", "ledger", "audit", "adminCeo", "payables"];
    const ceoTexts = /Cash Flow|прибылях и убытках|Управленческий баланс|profit and loss|balance sheet|Тавозуни идоравӣ|Журнал проводок|Журнал аудита|Резервные копии|Кредиторская задолженность/;
    for (const tree of [ru, en, tg] as Tree[]) {
      for (const role of ["CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER", null] as const) {
        const got = messagesForRole(tree, role);
        for (const ns of ceoOnly) expect(got, `${role}: ${ns}`).not.toHaveProperty(ns);
        expect(JSON.stringify(got), `${role}`).not.toMatch(ceoTexts);
      }
      for (const ns of ceoOnly) expect(tree, ns).toHaveProperty(ns);
      expect(messagesForRole(tree, "CASHIER")).toHaveProperty("reportsCash");
      expect(messagesForRole(tree, "CASHIER")).not.toHaveProperty("reportsAcc");
      expect(messagesForRole(tree, "ACCOUNTANT")).toHaveProperty("reportsAcc");
      expect(messagesForRole(tree, "ACCOUNTANT")).not.toHaveProperty("reportsCash");
      for (const role of ["CHIEF_ENGINEER", "REQUESTER", null] as const) for (const ns of ["reports", "reportsCash", "reportsAcc"]) expect(messagesForRole(tree, role), `${role}: ${ns}`).not.toHaveProperty(ns);
    }
  });
  it("директор получает словарь целиком; общие разделы есть у всех", () => {
    expect(messagesForRole(ru as Tree, "CEO")).toEqual(ru);
    expect(text(null)).toContain("Неверный адрес или пароль.");
  });
});

describe("ключи словаря в коде экранов", () => {
  it("каждый буквальный ключ вида «раздел.ключ» из src есть во всех трёх словарях (в том числе в условных выражениях)", async () => {
    const { readdirSync, readFileSync, statSync } = await import("node:fs");
    const { join } = await import("node:path");
    const files: string[] = [];
    const walk = (dir: string) => { for (const name of readdirSync(dir)) { const p = join(dir, name); if (statSync(p).isDirectory()) walk(p); else if (p.endsWith(".tsx")) files.push(p); } };
    walk(join(process.cwd(), "src"));
    const get = (dict: unknown, key: string) => key.split(".").reduce<unknown>((d, part) => (d && typeof d === "object" ? (d as Record<string, unknown>)[part] : undefined), dict);
    const tops = new Set(Object.keys(ru));
    const missing: string[] = [];
    for (const file of files) {
      // Ключ — строковый литерал внутри вызова t(...): t("a.b") и t(cond ? "a.b" : "a.c").
      for (const call of readFileSync(file, "utf8").matchAll(/\bt\(([^()`]*)\)/g)) {
        for (const lit of (call[1] ?? "").matchAll(/"([A-Za-z]+(?:\.[A-Za-z_0-9]+)+)"/g)) {
          const key = lit[1] ?? "";
          if (!tops.has(key.split(".")[0] ?? "")) continue;
          for (const [name, dict] of [["ru", ru], ["en", en], ["tg", tg]] as const) if (typeof get(dict, key) !== "string") missing.push(`${name}: ${key} (${file.split("/").pop()})`);
        }
      }
    }
    expect(missing).toEqual([]);
  });
});
